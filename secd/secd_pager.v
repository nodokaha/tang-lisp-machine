// =====================================================================
// secd_pager.v -- M4 paging layer for the SECD machine.
//
// Logical heap: HCELLS cells (default 262144 = 2MB), page = 64 cells
// (512B). Pages live in SDRAM (page p at word address p*256; a cell is
// 4 words: car_lo, car_hi, cdr_lo, cdr_hi). A BSRAM cache of NFRAMES
// frames (default 128 = 64KB) holds resident pages; a 4096-entry page
// table (BSRAM, 32-bit entries) maps page -> frame; an 8-entry TLB
// (registers, parallel match) caches translations. Replacement is
// CLOCK over per-frame valid/dirty/ref registers. Faults stall the
// CPU access that caused them -- they are never exceptions, and the
// CPU's transition counter does not advance while stalled.
//
// Page table entry: [31] resident, [30] dirty (mirror), [29] ref
// (mirror), [28:26] pin (=0), [25] readonly (=0), [24:18] frame,
// [17:0] spare (=0). Authoritative dirty/ref live in the per-frame
// registers; the PT fields are refreshed at fill/evict time.
//
// CPU interface: all requests are LEVELS, held stable by the CPU until
// the matching ready line rises.
//   rd_req/rd_idx            -> rd_ready + rd_car/rd_cdr (served record)
//   wr_req + write tuple     -> wr_ready (tuple-compare: cell writes
//     are idempotent, so re-presenting the committed tuple is
//     acknowledged immediately; a changed tuple is a new write)
//   mk_addr + mk_rd_req      -> mk_ready + mk_q (snapshot bit)
//   mk_we/mk_addr/mk_wd      -> mk_wr_ack
//   mk_clr                   -> mk_clr_done (bulk clear, see below)
//   load_we/load_idx/car/cdr -> load_busy (dedicated load path:
//     no-fill allocation straight into frames; sink pulses are sparse
//     enough that load_busy always drops between them)
//   pg_reset: flush TLB/frames and clear the page table in the
//     background (load_busy stays up until the clear finishes).
//   run_start: reset fault/evict/writeback counters.
//
// Mark bits: HCELLS bits in a reserved SDRAM region right after the
// heap image (word address HCELLS*4 + (idx>>4), bit idx[3:0]),
// accessed directly via sdram_ctrl, NOT through paging. A 1-word
// cache serves the sequential sweep; DSW's random accesses go through
// the same cache. mk_q is a snapshot taken when the read is served:
// mark writes update the cache but never the snapshot (matching the
// original async-read mark RAM semantics inside S_G_SWG).
// =====================================================================

`default_nettype none

module secd_pager #(
    parameter NFRAMES = 128,
    parameter HCELLS  = 262144,
    parameter LDEPTH  = 8         // load FIFO depth (cells);
                                  // measured max occupancy is 2
                                  // (2026-12-08), and depth 32 in
                                  // registers broke placement
                                  // (utilisation limit, 2026-12-09)
)(
    input  wire        clk,
    input  wire        rst_n,
    input  wire        pg_reset,
    input  wire        run_start,
    // CPU read channel
    input  wire        rd_req,
    input  wire [17:0] rd_idx,
    output wire        rd_ready,
    output wire [31:0] rd_car,
    output wire [31:0] rd_cdr,
    // CPU write channel
    input  wire        wr_req,
    input  wire [17:0] wr_idx,
    input  wire        wr_cwe,
    input  wire        wr_dwe,
    input  wire [31:0] wr_car,
    input  wire [31:0] wr_cdr,
    output wire        wr_ready,
    // mark channel
    input  wire [17:0] mk_addr,
    input  wire        mk_rd_req,
    output wire        mk_ready,
    output wire        mk_q,
    input  wire        mk_we,
    input  wire        mk_wd,
    output wire        mk_wr_ack,
    input  wire        mk_clr,
    output wire        mk_clr_done,
    // load channel
    input  wire        load_we,
    input  wire [17:0] load_idx,
    input  wire [31:0] load_car,
    input  wire [31:0] load_cdr,
    output wire        load_busy,
    output reg         load_overflow,
    // stats
    output reg  [31:0] fault_count,
    output reg  [31:0] evict_count,
    output reg  [31:0] wb_count,
    // SDRAM controller user interface (sdram_ctrl)
    output wire        sd_cmd_valid,
    output wire        sd_cmd_wr,
    output wire [24:0] sd_cmd_addr,
    output wire [15:0] sd_cmd_wdata,
    input  wire        sd_cmd_accept,
    input  wire        sd_cmd_done,
    input  wire [15:0] sd_rd_data,
    input  wire        sd_init_done
);

    localparam NPAGES = HCELLS / 64;
    localparam FAW    = $clog2(NFRAMES * 64);       // frame RAM addr width
    localparam [24:0] MARK_BASE = HCELLS * 4;       // word address
    localparam MARK_WORDS = HCELLS / 16;

    // ---------------- frame RAMs (car / cdr) ----------------
    reg [31:0] fcar_mem [0:NFRAMES*64-1];
    reg [31:0] fcdr_mem [0:NFRAMES*64-1];
    reg [31:0] fcar_q, fcdr_q;
    reg [FAW-1:0] f_ra, f_wa;
    reg        f_we_c, f_we_d;
    reg [31:0] f_wd_c, f_wd_d;
    always @(posedge clk) begin
        if (f_we_c) fcar_mem[f_wa] <= f_wd_c;
        fcar_q <= fcar_mem[f_ra];
    end
    always @(posedge clk) begin
        if (f_we_d) fcdr_mem[f_wa] <= f_wd_d;
        fcdr_q <= fcdr_mem[f_ra];
    end

    // ---------------- page table RAM ----------------
    reg [31:0] pt_mem [0:4095];
    reg [31:0] pt_q;
    reg [11:0] pt_ra, pt_wa;
    reg        pt_we;
    reg [31:0] pt_wd;
    always @(posedge clk) begin
        if (pt_we) pt_mem[pt_wa] <= pt_wd;
        pt_q <= pt_mem[pt_ra];
    end
    function [31:0] pt_entry;
        input res, dirty, refb;
        input [6:0] frame;
        pt_entry = {res, dirty, refb, 3'b0, 1'b0, frame, 18'b0};
    endfunction

    // ---------------- frame page-number RAM ----------------
    reg [11:0] fp_mem [0:NFRAMES-1];
    reg [11:0] fp_q;
    reg [6:0]  fp_ra, fp_wa;
    reg        fp_we;
    reg [11:0] fp_wd;
    always @(posedge clk) begin
        if (fp_we) fp_mem[fp_wa] <= fp_wd;
        fp_q <= fp_mem[fp_ra];
    end

    // ---------------- per-frame metadata registers ----------------
    reg [NFRAMES-1:0] f_valid, f_dirty, f_ref;
    reg [7:0]  alloc_ctr;           // next never-used frame (<= NFRAMES; 128 needs 8 bits!)
    reg [6:0]  hand;                // CLOCK hand

    // ---------------- TLB (8 entries, registers) ----------------
    reg        tlb_v [0:7];
    reg [11:0] tlb_page [0:7];
    reg [6:0]  tlb_frame [0:7];
    reg [2:0]  tlb_rr;
    integer ti;

    // ---------------- request selection (combinational) ----------------
    reg        load_phase;
    // Load FIFO (2026-12-08, plan A). The old 1-deep buffer only
    // captured a cell when the engine happened to be idle, so any
    // cell arriving during a page eviction/writeback/fill was
    // silently dropped: an SD boot of the 102 KB compiler image
    // lost 213 of 12,694 cells and ran a holed heap. The FIFO
    // absorbs arrivals across engine-busy windows; a push into a
    // full FIFO sets load_overflow, and the top level treats that
    // as a failed load (no CPU start) instead of running garbage.
    localparam LPW = (LDEPTH > 1) ? $clog2(LDEPTH) : 1;
    localparam LCW = $clog2(LDEPTH + 1);
    // mem2reg: GW5A Version A has no distributed RAM (S-SRAM 0K),
    // so these arrays must land in registers, not RAM16SDP4 cells
    // (same trap as secd_cpu's sup/pstk, 2026-11-29).
    (* mem2reg *) reg [17:0] lf_idx [0:LDEPTH-1];
    (* mem2reg *) reg [31:0] lf_car [0:LDEPTH-1];
    (* mem2reg *) reg [31:0] lf_cdr [0:LDEPTH-1];
    reg [LPW-1:0] lf_head, lf_tail;
    reg [LCW-1:0] lf_cnt;
    reg        finishing;   // run_start seen, FIFO not yet drained
    wire [17:0] lf_hidx = lf_idx[lf_head];
    wire [31:0] lf_hcar = lf_car[lf_head];
    wire [31:0] lf_hcdr = lf_cdr[lf_head];
    wire        lf_full = (lf_cnt == LDEPTH);

    wire        live_wr   = wr_req;
    wire [17:0] live_idx  = load_phase ? lf_hidx : (live_wr ? wr_idx : rd_idx);
    wire [11:0] live_page = live_idx[17:6];

    // TLB lookup on the live request
    reg        tlb_hit;
    reg [6:0]  tlb_hframe;
    always @* begin
        tlb_hit = 1'b0;
        tlb_hframe = 7'd0;
        for (ti = 0; ti < 8; ti = ti + 1)
            if (tlb_v[ti] && tlb_page[ti] == live_page) begin
                tlb_hit = 1'b1;
                tlb_hframe = tlb_frame[ti];
            end
    end

    // served read record
    reg        srv_valid;
    reg [17:0] srv_idx;
    reg [31:0] srv_car, srv_cdr;
    assign rd_ready = srv_valid && (srv_idx == rd_idx) && !load_phase;
    assign rd_car = srv_car;
    assign rd_cdr = srv_cdr;

    // committed write tuple
    reg        cmt_valid;
    reg [17:0] cmt_idx;
    reg        cmt_cwe, cmt_dwe;
    reg [31:0] cmt_car, cmt_cdr;
    assign wr_ready = cmt_valid && (cmt_idx == wr_idx) && (cmt_cwe == wr_cwe)
                   && (cmt_dwe == wr_dwe) && (cmt_car == wr_car)
                   && (cmt_cdr == wr_cdr) && !load_phase;

    wire rd_pending = rd_req && !rd_ready && !load_phase;
    wire wr_pending = wr_req && !wr_ready && !load_phase;
    wire ld_pending = load_phase && (lf_cnt != 0);

    // ---------------- SDRAM arbiter ----------------
    // Two clients (heap engine "h", mark engine "m"); one command at a
    // time through sdram_ctrl. Fair when both are pending.
    reg        h_req_r, m_req_r;
    wire       h_wr_c, m_wr_c;
    wire [24:0] h_addr_c, m_addr_c;
    wire [15:0] h_wdata_c, m_wdata_c;
    reg        h_grant, m_grant, h_done_p, m_done_p;
    localparam [1:0] A_IDLE = 0, A_CMD = 1, A_WAIT = 2;
    reg [1:0]  ast;
    reg        arb_m;               // client being served: 0=h, 1=m
    reg        last_m;              // last served client
    reg        cmd_wr_r;
    reg [24:0] cmd_addr_r;
    reg [15:0] cmd_wdata_r;
    reg        cmd_valid_r;
    assign sd_cmd_valid = cmd_valid_r;
    assign sd_cmd_wr    = cmd_wr_r;
    assign sd_cmd_addr  = cmd_addr_r;
    assign sd_cmd_wdata = cmd_wdata_r;

    always @(posedge clk) begin
        if (!rst_n) begin
            ast <= A_IDLE; cmd_valid_r <= 1'b0;
            h_grant <= 1'b0; m_grant <= 1'b0;
            h_done_p <= 1'b0; m_done_p <= 1'b0; last_m <= 1'b0;
        end else begin
            h_grant <= 1'b0; m_grant <= 1'b0;
            h_done_p <= 1'b0; m_done_p <= 1'b0;
            case (ast)
              A_IDLE: if (sd_init_done) begin
                  if (h_req_r && m_req_r) begin
                      arb_m <= ~last_m;
                      if (~last_m) begin
                          cmd_wr_r <= m_wr_c; cmd_addr_r <= m_addr_c;
                          cmd_wdata_r <= m_wdata_c; m_grant <= 1'b1;
                      end else begin
                          cmd_wr_r <= h_wr_c; cmd_addr_r <= h_addr_c;
                          cmd_wdata_r <= h_wdata_c; h_grant <= 1'b1;
                      end
                      cmd_valid_r <= 1'b1; ast <= A_CMD;
                  end else if (h_req_r) begin
                      arb_m <= 1'b0;
                      cmd_wr_r <= h_wr_c; cmd_addr_r <= h_addr_c;
                      cmd_wdata_r <= h_wdata_c; h_grant <= 1'b1;
                      cmd_valid_r <= 1'b1; ast <= A_CMD;
                  end else if (m_req_r) begin
                      arb_m <= 1'b1;
                      cmd_wr_r <= m_wr_c; cmd_addr_r <= m_addr_c;
                      cmd_wdata_r <= m_wdata_c; m_grant <= 1'b1;
                      cmd_valid_r <= 1'b1; ast <= A_CMD;
                  end
              end
              A_CMD: if (sd_cmd_accept) begin
                  cmd_valid_r <= 1'b0; ast <= A_WAIT;
              end
              A_WAIT: if (sd_cmd_done) begin
                  if (arb_m) m_done_p <= 1'b1; else h_done_p <= 1'b1;
                  last_m <= arb_m; ast <= A_IDLE;
              end
              default: ast <= A_IDLE;
            endcase
        end
    end

    // ---------------- heap engine ----------------
    localparam [3:0]
        E_IDLE  = 0,    // wait for a request
        E_PT    = 1,    // PT read address presented
        E_PTQ   = 2,    // pt_q valid: resident? / fault?
        E_EXECP = 3,    // present frame address (reads) / write (writes)
        E_EXECD = 4,    // frame read data valid -> latch served record
        E_CLK   = 5,    // CLOCK scan for a victim
        E_VICT  = 6,    // read victim's old page number
        E_VICT2 = 7,    // old page known: dirty? -> writeback
        E_OLDPT = 8,    // clear old page's PT entry, invalidate TLB
        E_WB_OP = 9,    // writeback burst: SDRAM ops
        E_FILL_OP = 10, // fill burst: SDRAM read ops
        E_FILL_W  = 11, // fill burst: write assembled cell into frame
        E_NEWPT = 12,   // write new page's PT entry + frame metadata
        E_CLRPT = 13;   // pg_reset: clear the whole page table
    reg [3:0]  est;
    // Load FIFO push/pop for the engine's always block. A pop
    // happens exactly when E_IDLE latches the head entry (ld has
    // priority there); a push is accepted when there is room, or
    // when a pop in the same cycle frees the slot.
    wire lf_pop    = (est == E_IDLE) && ld_pending;
    wire lf_push   = load_we && load_phase;
    wire lf_accept = lf_push && (!lf_full || lf_pop);
    // latched request
    reg        rq_wr, rq_load;
    reg [17:0] rq_idx;
    reg        rq_cwe, rq_dwe;
    reg [31:0] rq_car, rq_cdr;
    wire [11:0] rq_page = rq_idx[17:6];
    reg [6:0]  cur_frame;
    reg [6:0]  victim;
    reg        use_alloc;           // victim comes from alloc_ctr
    reg [11:0] old_page;
    reg        old_dirty;
    reg [5:0]  bi;                  // burst cell index
    reg [1:0]  oc;                  // burst word index 0..3
    reg        op_issued;           // SDRAM op granted, waiting done
    reg [31:0] fill_car, fill_cdr;  // fill assembly
    reg [11:0] clr_cnt;             // PT clear counter

    assign load_busy = load_phase && lf_full;

    // heap client SDRAM op parameters (combinational by burst context)
    wire [11:0] burst_page = (est == E_WB_OP) ? old_page : rq_page;
    assign h_wr_c    = (est == E_WB_OP);
    assign h_addr_c  = {5'b0, burst_page, bi, oc};
    assign h_wdata_c = (oc == 2'd0) ? fcar_q[15:0]  :
                       (oc == 2'd1) ? fcar_q[31:16] :
                       (oc == 2'd2) ? fcdr_q[15:0]  : fcdr_q[31:16];

    // frame RAM address muxes
    always @* begin
        f_ra = {cur_frame, rq_idx[5:0]};
        if (est == E_WB_OP)
            f_ra = {victim, bi};
    end
    always @* begin
        f_wa = {cur_frame, rq_idx[5:0]};
        f_we_c = 1'b0; f_we_d = 1'b0;
        f_wd_c = rq_car; f_wd_d = rq_cdr;
        if (est == E_EXECP && rq_wr) begin
            f_we_c = rq_cwe; f_we_d = rq_dwe;
        end else if (est == E_FILL_W) begin
            f_wa = {victim, bi};
            f_we_c = 1'b1; f_we_d = 1'b1;
            f_wd_c = fill_car; f_wd_d = fill_cdr;
        end
    end
    // page table port muxes
    always @* begin
        pt_ra = rq_page;
        if (est == E_CLRPT) pt_ra = clr_cnt;
        pt_we = 1'b0; pt_wa = rq_page; pt_wd = 32'b0;
        if (est == E_OLDPT) begin
            pt_we = 1'b1; pt_wa = old_page; pt_wd = 32'b0;
        end else if (est == E_NEWPT) begin
            pt_we = 1'b1; pt_wa = rq_page;
            pt_wd = pt_entry(1'b1, rq_load, 1'b1, victim);
        end else if (est == E_CLRPT) begin
            pt_we = 1'b1; pt_wa = clr_cnt; pt_wd = 32'b0;
        end
    end
    // frame page-number port muxes
    always @* begin
        fp_ra = victim;
        fp_we = (est == E_NEWPT);
        fp_wa = victim;
        fp_wd = rq_page;
    end

    integer fi;
    always @(posedge clk) begin
        if (!rst_n) begin
            est <= E_CLRPT; clr_cnt <= 12'd0;
            srv_valid <= 1'b0; cmt_valid <= 1'b0;
            lf_head <= {LPW{1'b0}}; lf_tail <= {LPW{1'b0}};
            lf_cnt <= {LCW{1'b0}}; finishing <= 1'b0;
            load_phase <= 1'b1;
            load_overflow <= 1'b0;
            f_valid <= {NFRAMES{1'b0}}; f_dirty <= {NFRAMES{1'b0}};
            f_ref <= {NFRAMES{1'b0}};
            alloc_ctr <= 8'd0; hand <= 7'd0; tlb_rr <= 3'd0;
            for (fi = 0; fi < 8; fi = fi + 1) tlb_v[fi] <= 1'b0;
            h_req_r <= 1'b0; op_issued <= 1'b0;
            fault_count <= 32'd0; evict_count <= 32'd0; wb_count <= 32'd0;
        end else if (pg_reset) begin
            est <= E_CLRPT; clr_cnt <= 12'd0;
            srv_valid <= 1'b0; cmt_valid <= 1'b0;
            lf_head <= {LPW{1'b0}}; lf_tail <= {LPW{1'b0}};
            lf_cnt <= {LCW{1'b0}}; finishing <= 1'b0;
            load_phase <= 1'b1;
            load_overflow <= 1'b0;
            f_valid <= {NFRAMES{1'b0}}; f_dirty <= {NFRAMES{1'b0}};
            f_ref <= {NFRAMES{1'b0}};
            alloc_ctr <= 8'd0; hand <= 7'd0; tlb_rr <= 3'd0;
            for (fi = 0; fi < 8; fi = fi + 1) tlb_v[fi] <= 1'b0;
            h_req_r <= 1'b0; op_issued <= 1'b0;
        end else begin
            if (run_start) begin
                srv_valid <= 1'b0; cmt_valid <= 1'b0;
                finishing <= 1'b1;
            end
            // load_phase ends only after the FIFO has fully drained
            // into frames. Client requests stay masked by load_phase
            // until then (rd_pending/wr_pending), so the CPU simply
            // waits on its first heap access and can never observe a
            // partially loaded heap.
            if (finishing && lf_cnt == 0 && est == E_IDLE) begin
                load_phase <= 1'b0;
                fault_count <= 32'd0; evict_count <= 32'd0;
                wb_count <= 32'd0;
                finishing <= 1'b0;
            end
            // load FIFO capture
            if (lf_push) begin
                if (lf_accept) begin
                    lf_idx[lf_tail] <= load_idx;
                    lf_car[lf_tail] <= load_car;
                    lf_cdr[lf_tail] <= load_cdr;
                    lf_tail <= lf_tail + 1'b1;
                end else begin
                    load_overflow <= 1'b1;
                end
            end
            if (lf_accept && !lf_pop)
                lf_cnt <= lf_cnt + 1'b1;
            else if (lf_pop && !lf_accept)
                lf_cnt <= lf_cnt - 1'b1;
            case (est)
              E_IDLE: begin
                  if (ld_pending || wr_pending || rd_pending) begin
                      rq_load <= ld_pending;
                      rq_wr   <= ld_pending || wr_pending;
                      rq_idx  <= live_idx;
                      rq_cwe  <= ld_pending ? 1'b1 : wr_cwe;
                      rq_dwe  <= ld_pending ? 1'b1 : wr_dwe;
                      rq_car  <= ld_pending ? lf_hcar : wr_car;
                      rq_cdr  <= ld_pending ? lf_hcdr : wr_cdr;
                      if (ld_pending) lf_head <= lf_head + 1'b1;
                      if (tlb_hit) begin
                          cur_frame <= tlb_hframe;
                          est <= E_EXECP;
                      end else begin
                          est <= E_PT;
                      end
                  end
              end
              E_PT: est <= E_PTQ;
              E_PTQ: begin
                  if (pt_q[31]) begin
                      // resident: install TLB, execute
                      cur_frame <= pt_q[24:18];
                      tlb_v[tlb_rr] <= 1'b1;
                      tlb_page[tlb_rr] <= rq_page;
                      tlb_frame[tlb_rr] <= pt_q[24:18];
                      tlb_rr <= tlb_rr + 3'd1;
                      est <= E_EXECP;
                  end else begin
                      fault_count <= fault_count + 32'd1;
                      if (alloc_ctr < NFRAMES) begin
                          use_alloc <= 1'b1;
                          victim <= alloc_ctr[6:0];
                          alloc_ctr <= alloc_ctr + 8'd1;
                          est <= rq_load ? E_NEWPT : E_FILL_OP;
                          bi <= 6'd0; oc <= 2'd0; op_issued <= 1'b0;
                      end else begin
                          use_alloc <= 1'b0;
                          est <= E_CLK;
                      end
                  end
              end
              E_EXECP: begin
                  if (rq_wr) begin
                      // frame write fires this cycle (combinational we)
                      cmt_valid <= 1'b1;
                      cmt_idx <= rq_idx; cmt_cwe <= rq_cwe; cmt_dwe <= rq_dwe;
                      cmt_car <= rq_car; cmt_cdr <= rq_cdr;
                      srv_valid <= 1'b0;
                      f_dirty[cur_frame] <= 1'b1;
                      f_ref[cur_frame] <= 1'b1;
                      est <= E_IDLE;
                  end else begin
                      est <= E_EXECD;
                  end
              end
              E_EXECD: begin
                  srv_valid <= 1'b1;
                  srv_idx <= rq_idx;
                  srv_car <= fcar_q; srv_cdr <= fcdr_q;
                  f_ref[cur_frame] <= 1'b1;
                  est <= E_IDLE;
              end
              E_CLK: begin
                  if (!f_valid[hand]) begin
                      victim <= hand;
                      hand <= (hand == NFRAMES-1) ? 7'd0 : hand + 7'd1;
                      est <= E_FILL_OP; bi <= 6'd0; oc <= 2'd0; op_issued <= 1'b0;
                  end else if (f_ref[hand]) begin
                      f_ref[hand] <= 1'b0;
                      hand <= (hand == NFRAMES-1) ? 7'd0 : hand + 7'd1;
                  end else begin
                      victim <= hand;
                      hand <= (hand == NFRAMES-1) ? 7'd0 : hand + 7'd1;
                      est <= E_VICT;
                  end
              end
              E_VICT: est <= E_VICT2;      // fp_q valid next cycle
              E_VICT2: begin
                  old_page <= fp_q;
                  old_dirty <= f_dirty[victim];
                  if (f_dirty[victim]) begin
                      wb_count <= wb_count + 32'd1;
                      est <= E_WB_OP; bi <= 6'd0; oc <= 2'd0; op_issued <= 1'b0;
                  end else begin
                      est <= E_OLDPT;
                  end
              end
              E_WB_OP: begin
                  // one SDRAM write per (bi, oc); frame data for cell bi
                  // was presented in the previous cycle (f_ra mux) and
                  // stays valid because f_ra holds {victim, bi} while
                  // oc==0 waits; for oc>0 fcar_q/fcdr_q are unchanged.
                  if (!op_issued) begin
                      h_req_r <= 1'b1;
                      if (h_grant) begin h_req_r <= 1'b0; op_issued <= 1'b1; end
                  end else if (h_done_p) begin
                      op_issued <= 1'b0;
                      if (oc == 2'd3) begin
                          oc <= 2'd0;
                          if (bi == 6'd63) est <= E_OLDPT;
                          else bi <= bi + 6'd1;
                      end else begin
                          oc <= oc + 2'd1;
                      end
                  end
              end
              E_OLDPT: begin
                  // PT write (comb) + TLB invalidate + metadata
                  evict_count <= evict_count + 32'd1;
                  f_valid[victim] <= 1'b0;
                  for (fi = 0; fi < 8; fi = fi + 1)
                      if (tlb_v[fi] && tlb_page[fi] == old_page)
                          tlb_v[fi] <= 1'b0;
                  est <= rq_load ? E_NEWPT : E_FILL_OP;
                  bi <= 6'd0; oc <= 2'd0; op_issued <= 1'b0;
              end
              E_FILL_OP: begin
                  if (!op_issued) begin
                      h_req_r <= 1'b1;
                      if (h_grant) begin h_req_r <= 1'b0; op_issued <= 1'b1; end
                  end else if (h_done_p) begin
                      op_issued <= 1'b0;
                      case (oc)
                        2'd0: fill_car[15:0]  <= sd_rd_data;
                        2'd1: fill_car[31:16] <= sd_rd_data;
                        2'd2: fill_cdr[15:0]  <= sd_rd_data;
                        2'd3: fill_cdr[31:16] <= sd_rd_data;
                      endcase
                      if (oc == 2'd3) begin
                          oc <= 2'd0; est <= E_FILL_W;
                      end else begin
                          oc <= oc + 2'd1;
                      end
                  end
              end
              E_FILL_W: begin
                  // frame write fires this cycle (combinational we)
                  if (bi == 6'd63) est <= E_NEWPT;
                  else begin bi <= bi + 6'd1; est <= E_FILL_OP; end
              end
              E_NEWPT: begin
                  // PT write + fp write fire this cycle (combinational)
                  f_valid[victim] <= 1'b1;
                  f_dirty[victim] <= rq_load;
                  f_ref[victim] <= 1'b1;
                  cur_frame <= victim;
                  tlb_v[tlb_rr] <= 1'b1;
                  tlb_page[tlb_rr] <= rq_page;
                  tlb_frame[tlb_rr] <= victim;
                  tlb_rr <= tlb_rr + 3'd1;
                  est <= E_EXECP;
              end
              E_CLRPT: begin
                  if (clr_cnt == 12'd4095) est <= E_IDLE;
                  else clr_cnt <= clr_cnt + 12'd1;
              end
              default: est <= E_IDLE;
            endcase
        end
    end

    // ---------------- mark engine ----------------
    // 1-word cache over the SDRAM mark region + bulk clear.
    reg        mc_valid, mc_dirty;
    reg [13:0] mc_waddr;            // word index within mark region
    reg [15:0] mc_data;
    reg        mk_srv_valid;
    reg [17:0] mk_srv_addr;
    reg        mk_srv_bit;
    reg        mk_ack_valid;
    reg [17:0] mk_ack_addr;
    reg        mk_ack_wd;
    reg        mk_clr_done_r;
    assign mk_ready   = mk_srv_valid && (mk_srv_addr == mk_addr);
    assign mk_q       = mk_srv_bit;
    assign mk_wr_ack  = mk_ack_valid && (mk_ack_addr == mk_addr) && (mk_ack_wd == mk_wd);
    assign mk_clr_done = mk_clr_done_r;

    localparam [2:0] M_IDLE = 0, M_FLUSH = 1, M_RD = 2, M_CLR = 3;
    reg [2:0]  mst;
    reg        m_op_issued;
    reg [13:0] clr_w;               // bulk-clear word counter
    reg        clr_op_issued;

    // mark client SDRAM op parameters
    assign m_wr_c    = (mst == M_FLUSH) || (mst == M_CLR);
    assign m_addr_c  = (mst == M_CLR) ? (MARK_BASE + {11'b0, clr_w}) :
                       (mst == M_FLUSH) ? (MARK_BASE + {11'b0, mc_waddr}) :
                                          (MARK_BASE + {11'b0, mk_addr[17:4]});
    assign m_wdata_c = (mst == M_CLR) ? 16'd0 : mc_data;

    wire mk_word_hit = mc_valid && (mc_waddr == mk_addr[17:4]);

    always @(posedge clk) begin
        if (!rst_n || pg_reset) begin
            mst <= M_IDLE;
            mc_valid <= 1'b0; mc_dirty <= 1'b0;
            mk_srv_valid <= 1'b0; mk_ack_valid <= 1'b0;
            mk_clr_done_r <= 1'b0;
            m_req_r <= 1'b0; m_op_issued <= 1'b0;
            clr_op_issued <= 1'b0; clr_w <= 14'd0;
        end else begin
            if (!mk_clr) mk_clr_done_r <= 1'b0;
            if (!mk_we)  mk_ack_valid <= 1'b0;
            case (mst)
              M_IDLE: begin
                  if (mk_clr && !mk_clr_done_r) begin
                      mc_valid <= 1'b0; mc_dirty <= 1'b0;
                      mk_srv_valid <= 1'b0;
                      clr_w <= 14'd0; clr_op_issued <= 1'b0;
                      mst <= M_CLR;
                  end else if (mk_we && !mk_wr_ack) begin
                      // 書き込みを受ける時点でスナップショットは
                      // 無効化する（ミス経路でも。さもないと書き
                      // 換えたビットの古い値が読みに戻ってしまう）
                      mk_srv_valid <= 1'b0;
                      if (mk_word_hit) begin
                          mc_data[mk_addr[3:0]] <= mk_wd;
                          mc_dirty <= 1'b1;
                          mk_ack_valid <= 1'b1;
                          mk_ack_addr <= mk_addr; mk_ack_wd <= mk_wd;
                          mk_srv_valid <= 1'b0;   // snapshot is stale now
                      end else begin
                          m_op_issued <= 1'b0;
                          mst <= mc_dirty ? M_FLUSH : M_RD;
                      end
                  end else if (mk_rd_req && !mk_ready) begin
                      if (mk_word_hit) begin
                          mk_srv_valid <= 1'b1;
                          mk_srv_addr <= mk_addr;
                          mk_srv_bit <= mc_data[mk_addr[3:0]];
                      end else begin
                          m_op_issued <= 1'b0;
                          mst <= mc_dirty ? M_FLUSH : M_RD;
                      end
                  end
              end
              M_FLUSH: begin
                  if (!m_op_issued) begin
                      m_req_r <= 1'b1;
                      if (m_grant) begin m_req_r <= 1'b0; m_op_issued <= 1'b1; end
                  end else if (m_done_p) begin
                      m_op_issued <= 1'b0; mc_dirty <= 1'b0;
                      mst <= M_RD;
                  end
              end
              M_RD: begin
                  if (!m_op_issued) begin
                      m_req_r <= 1'b1;
                      if (m_grant) begin m_req_r <= 1'b0; m_op_issued <= 1'b1; end
                  end else if (m_done_p) begin
                      m_op_issued <= 1'b0;
                      mc_valid <= 1'b1; mc_dirty <= 1'b0;
                      mc_waddr <= mk_addr[17:4];
                      mc_data <= sd_rd_data;
                      mst <= M_IDLE;
                  end
              end
              M_CLR: begin
                  if (!clr_op_issued) begin
                      m_req_r <= 1'b1;
                      if (m_grant) begin m_req_r <= 1'b0; clr_op_issued <= 1'b1; end
                  end else if (m_done_p) begin
                      clr_op_issued <= 1'b0;
                      if (clr_w == MARK_WORDS-1) begin
                          mk_clr_done_r <= 1'b1;
                          mst <= M_IDLE;
                      end else begin
                          clr_w <= clr_w + 14'd1;
                      end
                  end
              end
              default: mst <= M_IDLE;
            endcase
        end
    end

endmodule
