// =====================================================================
// sdram_ctrl.v — copy of hw-tests/sdram/sdram_ctrl.v (M4, 2026-11-29)
// Provenance: verified on the real board 2026-11-29 (full 64MB test,
// 0 errors; see hw-tests/sdram/README.md). Copied verbatim below the
// header so secd/ stays self-contained; the original lives in
// hw-tests/sdram/. Do not edit the copy without mirroring the change.
// =====================================================================
// sdram_ctrl.v — SDRAM controller for the Sipeed TANG_SDRAM module
// (Tang_sdram_xsds V1.1/V1.2, 2x Winbond W9825G6KH-6 = 64MB total).
//
// Module topology (from the official schematic, see README.md):
//   - Both chips share CLK, A[12:0], BA[1:0], DQ[15:0], DQM[1:0],
//     RAS#, CAS#, WE#. CKE is tied to +3.3V on the module.
//   - The single header "CS" line is a chip-select BIT, not a plain
//     active-low CS: it feeds U1's CS# directly and U2's CS# through a
//     74LVC1G04 inverter on the module. cs_bit=0 selects U1, cs_bit=1
//     selects U2. The deselected chip sees CS#=1 (deselect) for every
//     command, so init / refresh / mode-set must be issued once per
//     cs_bit value. (Same scheme as ZiyangYE's LicheeTang25k_SDRAM
//     controller, which runs this module at 133MHz.)
//
// Clocking: everything runs at 50MHz. The top level forwards an
// INVERTED clock to the SDRAM (sdram_clk = ~clk), so the chips sample
// commands on the falling edge of the system clock, halfway through
// each cycle — the classic low-speed scheme (also used by nestang).
// Read data is captured on that same falling edge, 3 SDRAM cycles
// (CAS latency 3) after the READ command, where it has >=12ns of
// setup margin.
//
// Accesses are single-word (burst length 1) with auto-precharge, so
// no row is ever left open and auto-refresh can be inserted between
// any two accesses. The controller refreshes autonomously whenever
// it is idle: one AUTO REFRESH per chip every 384 cycles (7.68us at
// 50MHz; the chips need 8192 refreshes per 64ms = one per 7.8125us).
//
// Timings at 50MHz (20ns cycle), all >=2x the W9825G6KH-6 minima:
//   power-up wait 200us, tRP 2 cyc (40ns), tRCD 2 cyc (40ns),
//   tRFC 5 cyc (100ns), tMRD 2 cyc, CAS latency 3, tAC max 5ns.
//
// User interface (word addresses, 2 bytes per word):
//   addr[24]    chip select bit (0=U1, 1=U2)
//   addr[23:11] row (8192), addr[10:9] bank (4), addr[8:0] column (512)
// Assert cmd_valid with cmd_wr/cmd_addr/cmd_wdata until cmd_accept
// pulses; cmd_done pulses when the access is complete (rd_data valid
// for reads). init_done is high once both chips are initialized.

`default_nettype none

module sdram_ctrl(
    input  wire        clk,
    input  wire        rst_n,
    // user interface
    input  wire        cmd_valid,
    input  wire        cmd_wr,
    input  wire [24:0] cmd_addr,
    input  wire [15:0] cmd_wdata,
    output wire        cmd_accept,
    output reg         cmd_done,
    output reg  [15:0] rd_data,
    output reg         init_done,
    // SDRAM pins (sdram_clk is driven by the top level as ~clk)
    output reg         sdram_cs,      // chip-select BIT (see header)
    output reg         sdram_ras_n,
    output reg         sdram_cas_n,
    output reg         sdram_we_n,
    output reg  [1:0]  sdram_ba,
    output reg  [12:0] sdram_a,
    output wire [1:0]  sdram_dqm,
    inout  wire [15:0] sdram_dq
);

    // ---- command encodings on {ras_n, cas_n, we_n} ----
    localparam [2:0] CMD_MRS = 3'b000,
                     CMD_REF = 3'b001,
                     CMD_PRE = 3'b010,
                     CMD_ACT = 3'b011,
                     CMD_WR  = 3'b100,
                     CMD_RD  = 3'b101,
                     CMD_NOP = 3'b111;

    // Mode register: burst length 1, sequential, CAS latency 3,
    // single-location write (A9=1). BA must be 0 when MRS is issued.
    localparam [12:0] MODE_REG = 13'h0230;

    localparam [3:0] S_INIT = 4'd0,
                     S_IDLE = 4'd1,
                     S_ACC  = 4'd2,
                     S_REF  = 4'd3;

    reg [3:0]  state;
    reg [4:0]  cyc;          // cycle counter within ACC/REF sequences
    reg [13:0] wait_cnt;     // power-up / init step wait counter
    reg [4:0]  init_step;
    reg        acc_wr;
    reg [24:0] acc_addr;
    reg [15:0] acc_wdata;

    // ---- DQ tristate ----
    reg [15:0] dq_out;
    reg        dq_oe;
    assign sdram_dq  = dq_oe ? dq_out : 16'hzzzz;
    assign sdram_dqm = 2'b00;   // both bytes always enabled

    // ---- read capture on the falling edge (SDRAM clock edge) ----
    reg        cap_en;
    reg [15:0] dq_cap;
    always @(negedge clk) begin
        if (cap_en) dq_cap <= sdram_dq;
    end

    // ---- refresh timer: due every 384 cycles (7.68us) ----
    reg [8:0] ref_timer;
    reg       ref_due;
    always @(posedge clk) begin
        if (!rst_n || state == S_INIT) begin
            ref_timer <= 9'd0;
            ref_due   <= 1'b0;
        end else if (state == S_REF && cyc == 5'd0) begin
            ref_due   <= 1'b0;   // refresh sequence started
            ref_timer <= 9'd0;
        end else if (ref_timer == 9'd383) begin
            ref_timer <= 9'd0;
            ref_due   <= 1'b1;
        end else begin
            ref_timer <= ref_timer + 9'd1;
        end
    end

    assign cmd_accept = (state == S_IDLE) && !ref_due && cmd_valid;

    // ---- init step table ----
    // Each step issues one command (or the long power-up wait), then
    // waits. Steps run for chip 0 first, then chip 1.
    reg [2:0]  step_cmd;
    reg        step_cs;
    reg [13:0] step_wait;
    always @* begin
        step_cmd  = CMD_NOP;
        step_cs   = 1'b0;
        step_wait = 14'd1;
        case (init_step)
            5'd0:  step_wait = 14'd10000;              // 200us power-up
            5'd1:  begin step_cmd = CMD_PRE; step_cs = 1'b0; step_wait = 14'd2; end
            5'd2:  begin step_cmd = CMD_REF; step_cs = 1'b0; step_wait = 14'd5; end
            5'd3:  begin step_cmd = CMD_REF; step_cs = 1'b0; step_wait = 14'd5; end
            5'd4:  begin step_cmd = CMD_REF; step_cs = 1'b0; step_wait = 14'd5; end
            5'd5:  begin step_cmd = CMD_REF; step_cs = 1'b0; step_wait = 14'd5; end
            5'd6:  begin step_cmd = CMD_MRS; step_cs = 1'b0; step_wait = 14'd2; end
            5'd7:  begin step_cmd = CMD_PRE; step_cs = 1'b1; step_wait = 14'd2; end
            5'd8:  begin step_cmd = CMD_REF; step_cs = 1'b1; step_wait = 14'd5; end
            5'd9:  begin step_cmd = CMD_REF; step_cs = 1'b1; step_wait = 14'd5; end
            5'd10: begin step_cmd = CMD_REF; step_cs = 1'b1; step_wait = 14'd5; end
            5'd11: begin step_cmd = CMD_REF; step_cs = 1'b1; step_wait = 14'd5; end
            5'd12: begin step_cmd = CMD_MRS; step_cs = 1'b1; step_wait = 14'd2; end
            default: step_wait = 14'd1;
        endcase
    end

    // ---- main FSM ----
    always @(posedge clk) begin
        if (!rst_n) begin
            state        <= S_INIT;
            cyc          <= 5'd0;
            wait_cnt     <= 14'd0;
            init_step    <= 5'd0;
            init_done    <= 1'b0;
            cmd_done     <= 1'b0;
            rd_data      <= 16'd0;
            dq_oe        <= 1'b0;
            dq_out       <= 16'd0;
            cap_en       <= 1'b0;
            sdram_cs     <= 1'b0;
            {sdram_ras_n, sdram_cas_n, sdram_we_n} <= CMD_NOP;
            sdram_ba     <= 2'b00;
            sdram_a      <= 13'd0;
            acc_wr       <= 1'b0;
            acc_addr     <= 25'd0;
            acc_wdata    <= 16'd0;
        end else begin
            cmd_done <= 1'b0;
            case (state)
            // ---------------- init ----------------
            S_INIT: begin
                {sdram_ras_n, sdram_cas_n, sdram_we_n} <= CMD_NOP;
                sdram_cs <= step_cs;
                dq_oe    <= 1'b0;
                cap_en   <= 1'b0;
                if (wait_cnt == 14'd0) begin
                    // first cycle of the step: issue the command
                    if (init_step != 5'd0) begin
                        {sdram_ras_n, sdram_cas_n, sdram_we_n} <= step_cmd;
                        if (step_cmd == CMD_PRE)
                            sdram_a <= 13'h0400;        // A10=1: all banks
                        else if (step_cmd == CMD_MRS)
                            sdram_a <= MODE_REG;
                        else
                            sdram_a <= 13'd0;
                        sdram_ba <= 2'b00;
                    end
                    wait_cnt <= step_wait - 14'd1;
                end else if (wait_cnt == 14'd1) begin
                    wait_cnt <= 14'd0;
                    if (init_step == 5'd12) begin
                        state     <= S_IDLE;
                        init_done <= 1'b1;
                    end else begin
                        init_step <= init_step + 5'd1;
                    end
                end else begin
                    wait_cnt <= wait_cnt - 14'd1;
                end
            end
            // ---------------- idle ----------------
            S_IDLE: begin
                {sdram_ras_n, sdram_cas_n, sdram_we_n} <= CMD_NOP;
                dq_oe  <= 1'b0;
                cap_en <= 1'b0;
                if (ref_due) begin
                    state <= S_REF;
                    cyc   <= 5'd0;
                end else if (cmd_valid) begin
                    acc_wr    <= cmd_wr;
                    acc_addr  <= cmd_addr;
                    acc_wdata <= cmd_wdata;
                    // ACTIVE: row address + bank + chip
                    {sdram_ras_n, sdram_cas_n, sdram_we_n} <= CMD_ACT;
                    sdram_cs <= cmd_addr[24];
                    sdram_ba <= cmd_addr[10:9];
                    sdram_a  <= cmd_addr[23:11];
                    state    <= S_ACC;
                    cyc      <= 5'd0;
                end
            end
            // ---------------- access ----------------
            // cyc0: ACTIVE (issued in S_IDLE)   cyc1: NOP (tRCD)
            // cyc2: READ/WRITE + auto-precharge
            // write: done at cyc5.  read: DQ captured on the falling
            // edge inside cyc6, done at cyc7 entry (see header).
            S_ACC: begin
                {sdram_ras_n, sdram_cas_n, sdram_we_n} <= CMD_NOP;
                cyc <= cyc + 5'd1;
                if (cyc == 5'd1) begin
                    {sdram_ras_n, sdram_cas_n, sdram_we_n} <= acc_wr ? CMD_WR : CMD_RD;
                    sdram_cs <= acc_addr[24];
                    sdram_ba <= acc_addr[10:9];
                    sdram_a  <= {2'b00, 1'b1, 1'b0, acc_addr[8:0]}; // A10=1 auto-precharge, A9=0, col=A8:0
                    if (acc_wr) begin
                        dq_out <= acc_wdata;
                        dq_oe  <= 1'b1;
                    end
                end
                if (cyc == 5'd2) dq_oe <= 1'b0;
                if (!acc_wr && cyc == 5'd5) cap_en <= 1'b1;
                if (!acc_wr && cyc == 5'd6) cap_en <= 1'b0;
                if (acc_wr && cyc == 5'd4) begin
                    cmd_done <= 1'b1;
                    state    <= S_IDLE;
                end
                if (!acc_wr && cyc == 5'd6) begin
                    rd_data  <= dq_cap;
                    cmd_done <= 1'b1;
                    state    <= S_IDLE;
                end
            end
            // ---------------- refresh ----------------
            // cyc0: REF chip0, cyc1-4 wait (tRFC), cyc5: REF chip1,
            // cyc6-9 wait, done.
            S_REF: begin
                {sdram_ras_n, sdram_cas_n, sdram_we_n} <= CMD_NOP;
                cyc <= cyc + 5'd1;
                if (cyc == 5'd0) begin
                    {sdram_ras_n, sdram_cas_n, sdram_we_n} <= CMD_REF;
                    sdram_cs <= 1'b0;
                end
                if (cyc == 5'd5) begin
                    {sdram_ras_n, sdram_cas_n, sdram_we_n} <= CMD_REF;
                    sdram_cs <= 1'b1;
                end
                if (cyc == 5'd9) state <= S_IDLE;
            end
            default: state <= S_INIT;
            endcase
        end
    end

endmodule

`default_nettype wire
