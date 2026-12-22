// sd_boot.v — SECD M2 の SD ブートローダ。
// 電源投入後、SD カード（SPI モード）からルートディレクトリの
// SECDIMG.BIN を読み、TLHS イメージとして tlhs_sink へ流す。
// 成功で done_ok、失敗（カードなし／ファイルなし／破損）で
// done_fail を 1 サイクル出し、トップが UART 転送待ちへ
// フォールバックする。
//
// 意味論の手本は TangLisp の lisp_sd.c（sd_init / sd_read_block /
// fat_mount / fat_find）：
//   CMD0（リトライ）→ CMD8 → ACMD41 → 高速化 → CMD58（CCS）
//   → MBR/BPB → ルート走査 → FAT チェーンを辿ってファイル読込
// SPI クロックは soc.v と同じ作法（初期化は半周期 62 サイクル
// ≒403kHz、転送は 6 サイクル≒4.2MHz、モード 0、MSB first）。
// セクタはバッファに溜めず、流れてくるバイト列をその場で
// 解釈する（MBR/BPB のフィールド、ディレクトリエントリ、
// FAT エントリはバイト位置で拾う）。ペイロードはシンクへ直通。
// 簡略化：exFAT の OEM 名チェックは省略（BPB の妥当性検査で
// 実質弾かれる）。リトライ上限は C と同じオーダーに置いた。

`default_nettype none

module sd_boot(
    input  wire       clk,
    input  wire       rst,
    input  wire       start,
    output reg        busy,
    output reg        done_ok,
    output reg        done_fail,
    output reg        sink_start,
    output reg        byte_valid,
    output reg  [7:0] byte_data,
    input  wire       img_ok,
    input  wire       img_bad,
    input  wire       hdr_bad,
    output wire       sd_sck,
    output wire       sd_mosi,
    input  wire       sd_miso,
    output wire       sd_cs
);

    // ---------------- SPI バイトエンジン（soc.v と同じ作法） ----
    reg        cs_assert = 1'b0;
    reg        spi_fast = 1'b0;
    reg        e_busy = 1'b0;
    reg        e_sck = 1'b0;
    reg  [7:0] e_tx = 8'hFF;
    reg  [7:0] e_rx = 8'd0;
    reg  [2:0] e_bits = 3'd0;
    reg  [6:0] e_phase = 7'd0;
    reg        miso_s1 = 1'b1, miso_s2 = 1'b1;
    reg        eng_go = 1'b0;       // FSM が 1 サイクルだけ立てる
    reg  [7:0] eng_tx = 8'hFF;
    reg        eng_done = 1'b0;     // エンジンが 1 サイクルだけ立てる

    wire [6:0] e_div = spi_fast ? 7'd6 : 7'd62;
    assign sd_sck = e_sck;
    assign sd_mosi = e_tx[7];
    assign sd_cs = ~cs_assert;

    always @(posedge clk) begin
        if (rst) begin
            e_busy <= 1'b0; e_sck <= 1'b0; e_tx <= 8'hFF;
            e_rx <= 8'd0; e_bits <= 3'd0; e_phase <= 7'd0;
            miso_s1 <= 1'b1; miso_s2 <= 1'b1; eng_done <= 1'b0;
        end else begin
            miso_s1 <= sd_miso;
            miso_s2 <= miso_s1;
            eng_done <= 1'b0;
            if (eng_go && !e_busy) begin
                e_tx <= eng_tx; e_bits <= 3'd0; e_phase <= 7'd0;
                e_sck <= 1'b0; e_busy <= 1'b1;
            end else if (e_busy) begin
                if (e_phase == e_div - 7'd1) begin
                    e_phase <= 7'd0;
                    if (!e_sck) begin
                        e_sck <= 1'b1;
                        e_rx <= {e_rx[6:0], miso_s2};
                    end else begin
                        e_sck <= 1'b0;
                        if (e_bits == 3'd7) begin
                            e_busy <= 1'b0;
                            eng_done <= 1'b1;
                        end else begin
                            e_bits <= e_bits + 3'd1;
                            e_tx <= {e_tx[6:0], 1'b1};
                        end
                    end
                end else begin
                    e_phase <= e_phase + 7'd1;
                end
            end
        end
    end

    // ---------------- メイン FSM ----------------
    localparam B_IDLE = 6'd0, B_WAIT = 6'd1, B_CLK80 = 6'd2,
               B_C0 = 6'd3, B_C0R = 6'd4, B_C0E = 6'd5,
               B_XTRA = 6'd6,
               B_C8 = 6'd7, B_C8R = 6'd8, B_RDB = 6'd9, B_C8C = 6'd10,
               B_A55 = 6'd11, B_A55R = 6'd12, B_A41 = 6'd13,
               B_A41R = 6'd14, B_FAST = 6'd15, B_C58 = 6'd16,
               B_C58R = 6'd17, B_C58C = 6'd18,
               B_BLK = 6'd19, B_TOK = 6'd20, B_DATA = 6'd21,
               B_CRC = 6'd22, B_BLKFIN = 6'd23,
               B_MBR = 6'd24, B_MBRR = 6'd25, B_BPBR = 6'd26,
               B_BPBCHK = 6'd27,
               B_DIRSEC = 6'd28, B_DIRR = 6'd29,
               B_FAT1 = 6'd30, B_FAT1R = 6'd31, B_FAT2R = 6'd32,
               B_FATDONE = 6'd33,
               B_FSETUP = 6'd34, B_FSEC = 6'd35, B_FR = 6'd36,
               B_OK = 6'd37, B_FAIL = 6'd38,
               C_SEND = 6'd39, C_POLL = 6'd40,
               B_DIRNX = 6'd41, B_FNX = 6'd42, B_DBSUM = 6'd43;

    localparam DEST_B0 = 2'd0, DEST_DIR = 2'd1,
               DEST_FAT = 2'd2, DEST_SINK = 2'd3;

    reg [5:0]  state /* verilator public */;
    reg        x_pend;              // バイト転送を発行済み
    reg [19:0] wait_cnt;
    reg [5:0]  wait_ret;
    reg [3:0]  clk_cnt;
    reg [5:0]  xtra_ret;

    // コマンド発行ヘルパ
    reg [5:0]  cmd_idx;
    reg [31:0] cmd_arg;
    reg [7:0]  cmd_crc;
    reg [5:0]  cmd_ret;
    reg [2:0]  cmd_step;
    reg [7:0]  poll_cnt;
    reg [7:0]  cmd_r1;

    // R7/OCR 読みヘルパ
    reg [7:0]  rbx [0:3];
    reg [2:0]  rb_idx, rb_n;
    reg [5:0]  rb_ret;

    // SD 初期化の状態
    reg [6:0]  att0;
    reg [9:0]  attA;
    reg        v2_r, ccs_r;

    // ブロック読み
    reg [31:0] br_lba;
    reg [1:0]  br_dest;
    reg [5:0]  br_ret;
    reg        br_err;
    reg [16:0] tok_cnt;
    reg [9:0]  bidx;
    reg [1:0]  crc_cnt;

    // B0（MBR/BPB）ラッチ
    reg [7:0]  f_b0, spc_r, nfats_r, ptype_r, sig0_r, sig1_r;
    reg [15:0] bps_r, res_r;
    reg [31:0] fatsz_r, root_r, plba_r, part_lba;
    reg [31:0] fat_begin_r, data_begin_r;
    reg [7:0]  t0, t1, t2;
    // 乗算は DSP に推論されると配置できない（M1 の教訓）ので、
    // spc（FAT では常に 2 の冪）はシフトで、nfats*fatsz は累算で
    reg [2:0]  spc_log;
    reg [31:0] db_acc;
    reg [7:0]  db_cnt;

    // ディレクトリ走査
    reg [31:0] cur_clu, dir_sec;
    reg [11:0] guard;
    reg        file_found, dir_end, entry_skip, name_match;
    reg [31:0] clu_b, sz_b, file_clu, file_size;

    // FAT 引き
    reg [31:0] fat_clu, fat_val, next_clu, fsec_r;
    reg [8:0]  fofs_r;
    reg [8:0]  cap_lo;
    reg [2:0]  cap_cnt, fat_pos;
    reg [5:0]  fat_ret;

    // ファイル流し
    reg [31:0] f_clu, f_sec, f_total, f_guard;
    reg [31:0] strm_cnt;  // 17bitだと128KiBで巻き戻りmagic再武装
                          // (モニタ214,808BがSD起動不可だった、2026-12-13)
    reg        magic_ok, magic_bad, s_ok_r, s_bad_r;

    // "SECDIMG BIN" の名前バイト
    function [7:0] name_ch(input [3:0] i);
        case (i)
            4'd0: name_ch = 8'h53;  // S
            4'd1: name_ch = 8'h45;  // E
            4'd2: name_ch = 8'h43;  // C
            4'd3: name_ch = 8'h44;  // D
            4'd4: name_ch = 8'h49;  // I
            4'd5: name_ch = 8'h4D;  // M
            4'd6: name_ch = 8'h47;  // G
            4'd7: name_ch = 8'h20;  // (space)
            4'd8: name_ch = 8'h42;  // B
            4'd9: name_ch = 8'h49;  // I
            4'd10: name_ch = 8'h4E; // N
            default: name_ch = 8'h00;
        endcase
    endfunction

    function [7:0] magic_ch(input [1:0] i);
        case (i)
            2'd0: magic_ch = 8'h54; // T
            2'd1: magic_ch = 8'h4C; // L
            2'd2: magic_ch = 8'h48; // H
            default: magic_ch = 8'h53; // S
        endcase
    endfunction

    wire [31:0] foff32 = {fat_clu[29:0], 2'b00};
    wire [31:0] clu_lba = data_begin_r + ((cur_clu - 32'd2) << spc_log);
    wire [31:0] f_lba = data_begin_r + ((f_clu - 32'd2) << spc_log);

    always @(posedge clk) begin
        if (rst) begin
            state <= B_IDLE; busy <= 1'b0;
            done_ok <= 1'b0; done_fail <= 1'b0;
            sink_start <= 1'b0; byte_valid <= 1'b0; byte_data <= 8'd0;
            eng_go <= 1'b0; eng_tx <= 8'hFF; x_pend <= 1'b0;
            cs_assert <= 1'b0; spi_fast <= 1'b0;
            wait_cnt <= 20'd0; wait_ret <= B_IDLE; clk_cnt <= 4'd0;
            xtra_ret <= B_IDLE;
            cmd_idx <= 6'd0; cmd_arg <= 32'd0; cmd_crc <= 8'd0;
            cmd_ret <= B_IDLE; cmd_step <= 3'd0; poll_cnt <= 8'd0;
            cmd_r1 <= 8'hFF;
            rb_idx <= 3'd0; rb_n <= 3'd0; rb_ret <= B_IDLE;
            att0 <= 7'd0; attA <= 10'd0; v2_r <= 1'b0; ccs_r <= 1'b0;
            br_lba <= 32'd0; br_dest <= DEST_B0; br_ret <= B_IDLE;
            br_err <= 1'b0; tok_cnt <= 17'd0; bidx <= 10'd0;
            crc_cnt <= 2'd0;
            f_b0 <= 8'd0; spc_r <= 8'd0; nfats_r <= 8'd0;
            ptype_r <= 8'd0; sig0_r <= 8'd0; sig1_r <= 8'd0;
            bps_r <= 16'd0; res_r <= 16'd0;
            fatsz_r <= 32'd0; root_r <= 32'd0; plba_r <= 32'd0;
            part_lba <= 32'd0; fat_begin_r <= 32'd0;
            data_begin_r <= 32'd0; t0 <= 8'd0; t1 <= 8'd0; t2 <= 8'd0;
            cur_clu <= 32'd0; dir_sec <= 32'd0; guard <= 12'd0;
            file_found <= 1'b0; dir_end <= 1'b0; entry_skip <= 1'b0;
            name_match <= 1'b0;
            clu_b <= 32'd0; sz_b <= 32'd0; file_clu <= 32'd0;
            file_size <= 32'd0;
            fat_clu <= 32'd0; fat_val <= 32'd0; next_clu <= 32'd0;
            fsec_r <= 32'd0; fofs_r <= 9'd0; cap_lo <= 9'd0;
            cap_cnt <= 3'd0; fat_pos <= 3'd0; fat_ret <= B_IDLE;
            f_clu <= 32'd0; f_sec <= 32'd0; f_total <= 32'd0;
            f_guard <= 32'd0; strm_cnt <= 32'd0;
            magic_ok <= 1'b0; magic_bad <= 1'b0;
            s_ok_r <= 1'b0; s_bad_r <= 1'b0;
        end else begin
            eng_go <= 1'b0;
            done_ok <= 1'b0; done_fail <= 1'b0;
            sink_start <= 1'b0; byte_valid <= 1'b0;
            if (img_ok) s_ok_r <= 1'b1;
            if (img_bad || hdr_bad) s_bad_r <= 1'b1;
            case (state)
            B_IDLE: begin
                if (start) begin
                    busy <= 1'b1;
                    spi_fast <= 1'b0; cs_assert <= 1'b0;
                    att0 <= 7'd0; attA <= 10'd0;
                    wait_cnt <= 20'd262144; wait_ret <= B_CLK80;
                    clk_cnt <= 4'd0;
                    state <= B_WAIT;
                end
            end
            B_WAIT: begin
                if (wait_cnt == 20'd0) state <= wait_ret;
                else wait_cnt <= wait_cnt - 20'd1;
            end
            B_CLK80: begin
                if (!x_pend) begin
                    eng_tx <= 8'hFF; eng_go <= 1'b1; x_pend <= 1'b1;
                end else if (eng_done) begin
                    x_pend <= 1'b0;
                    if (clk_cnt == 4'd9) state <= B_C0;
                    else clk_cnt <= clk_cnt + 4'd1;
                end
            end
            // ---- CMD0 ----
            B_C0: begin
                cs_assert <= 1'b1;
                cmd_idx <= 6'd0; cmd_arg <= 32'd0; cmd_crc <= 8'h95;
                cmd_ret <= B_C0R; cmd_step <= 3'd0;
                state <= C_SEND;
            end
            B_C0R: begin
                cs_assert <= 1'b0;
                xtra_ret <= B_C0E;
                state <= B_XTRA;
            end
            B_C0E: begin
                if (cmd_r1 == 8'h01) begin
                    state <= B_C8;
                end else if (att0 == 7'd99) begin
                    state <= B_FAIL;
                end else begin
                    att0 <= att0 + 7'd1;
                    wait_cnt <= 20'd10000; wait_ret <= B_C0;
                    state <= B_WAIT;
                end
            end
            B_XTRA: begin
                if (!x_pend) begin
                    eng_tx <= 8'hFF; eng_go <= 1'b1; x_pend <= 1'b1;
                end else if (eng_done) begin
                    x_pend <= 1'b0;
                    state <= xtra_ret;
                end
            end
            // ---- CMD8 ----
            B_C8: begin
                cs_assert <= 1'b1;
                cmd_idx <= 6'd8; cmd_arg <= 32'h000001AA;
                cmd_crc <= 8'h87; cmd_ret <= B_C8R; cmd_step <= 3'd0;
                state <= C_SEND;
            end
            B_C8R: begin
                if (cmd_r1 == 8'h01) begin
                    rb_idx <= 3'd0; rb_n <= 3'd4; rb_ret <= B_C8C;
                    state <= B_RDB;
                end else if (cmd_r1 == 8'h05) begin
                    cs_assert <= 1'b0; v2_r <= 1'b0;
                    state <= B_A55;
                end else begin
                    cs_assert <= 1'b0;
                    state <= B_FAIL;
                end
            end
            B_RDB: begin
                if (!x_pend) begin
                    eng_tx <= 8'hFF; eng_go <= 1'b1; x_pend <= 1'b1;
                end else if (eng_done) begin
                    x_pend <= 1'b0;
                    rbx[rb_idx] <= e_rx;
                    if (rb_idx == rb_n - 3'd1) state <= rb_ret;
                    else rb_idx <= rb_idx + 3'd1;
                end
            end
            B_C8C: begin
                cs_assert <= 1'b0;
                if (rbx[2] == 8'h01 && rbx[3] == 8'hAA) begin
                    v2_r <= 1'b1;
                    state <= B_A55;
                end else begin
                    state <= B_FAIL;
                end
            end
            // ---- ACMD41 ----
            B_A55: begin
                cs_assert <= 1'b1;
                cmd_idx <= 6'd55; cmd_arg <= 32'd0; cmd_crc <= 8'hFF;
                cmd_ret <= B_A55R; cmd_step <= 3'd0;
                state <= C_SEND;
            end
            B_A55R: begin
                cs_assert <= 1'b0;
                if (cmd_r1 != 8'h00 && cmd_r1 != 8'h01)
                    state <= B_FAIL;
                else
                    state <= B_A41;
            end
            B_A41: begin
                cs_assert <= 1'b1;
                cmd_idx <= 6'd41;
                cmd_arg <= v2_r ? 32'h40000000 : 32'd0;
                cmd_crc <= 8'hFF; cmd_ret <= B_A41R; cmd_step <= 3'd0;
                state <= C_SEND;
            end
            B_A41R: begin
                cs_assert <= 1'b0;
                if (cmd_r1 == 8'h00) begin
                    state <= B_FAST;
                end else if (cmd_r1 == 8'h01 && attA < 10'd999) begin
                    attA <= attA + 10'd1;
                    wait_cnt <= 20'd50000; wait_ret <= B_A55;
                    state <= B_WAIT;
                end else begin
                    state <= B_FAIL;
                end
            end
            B_FAST: begin
                spi_fast <= 1'b1;
                state <= B_C58;
            end
            // ---- CMD58 ----
            B_C58: begin
                cs_assert <= 1'b1;
                cmd_idx <= 6'd58; cmd_arg <= 32'd0; cmd_crc <= 8'hFF;
                cmd_ret <= B_C58R; cmd_step <= 3'd0;
                state <= C_SEND;
            end
            B_C58R: begin
                if (cmd_r1 != 8'h00) begin
                    cs_assert <= 1'b0;
                    state <= B_FAIL;
                end else begin
                    rb_idx <= 3'd0; rb_n <= 3'd4; rb_ret <= B_C58C;
                    state <= B_RDB;
                end
            end
            B_C58C: begin
                cs_assert <= 1'b0;
                ccs_r <= rbx[0][6];
                state <= B_MBR;
            end
            // ---- ブロック読み（CMD17） ----
            B_BLK: begin
                cs_assert <= 1'b1;
                br_err <= 1'b0; tok_cnt <= 17'd0;
                cmd_idx <= 6'd17;
                cmd_arg <= ccs_r ? br_lba : (br_lba << 9);
                cmd_crc <= 8'hFF; cmd_ret <= B_TOK; cmd_step <= 3'd0;
                state <= C_SEND;
            end
            B_TOK: begin
                if (!x_pend) begin
                    eng_tx <= 8'hFF; eng_go <= 1'b1; x_pend <= 1'b1;
                end else if (eng_done) begin
                    x_pend <= 1'b0;
                    if (cmd_r1 != 8'h00) begin
                        br_err <= 1'b1;
                        state <= B_BLKFIN;
                    end else if (e_rx == 8'hFE) begin
                        bidx <= 10'd0;
                        state <= B_DATA;
                    end else if (e_rx != 8'hFF) begin
                        br_err <= 1'b1;
                        state <= B_BLKFIN;
                    end else if (tok_cnt == 17'd99999) begin
                        br_err <= 1'b1;
                        state <= B_BLKFIN;
                    end else begin
                        tok_cnt <= tok_cnt + 17'd1;
                    end
                end
            end
            B_DATA: begin
                if (!x_pend) begin
                    eng_tx <= 8'hFF; eng_go <= 1'b1; x_pend <= 1'b1;
                end else if (eng_done) begin
                    x_pend <= 1'b0;
                    // ---- バイト消費（行き先別） ----
                    case (br_dest)
                    DEST_B0: begin
                        if (bidx == 10'd0) f_b0 <= e_rx;
                        if (bidx == 10'd11) t0 <= e_rx;
                        if (bidx == 10'd12) bps_r <= {e_rx, t0};
                        if (bidx == 10'd13) spc_r <= e_rx;
                        if (bidx == 10'd14) t0 <= e_rx;
                        if (bidx == 10'd15) res_r <= {e_rx, t0};
                        if (bidx == 10'd16) nfats_r <= e_rx;
                        if (bidx == 10'd36) t0 <= e_rx;
                        if (bidx == 10'd37) t1 <= e_rx;
                        if (bidx == 10'd38) t2 <= e_rx;
                        if (bidx == 10'd39) fatsz_r <= {e_rx, t2, t1, t0};
                        if (bidx == 10'd44) t0 <= e_rx;
                        if (bidx == 10'd45) t1 <= e_rx;
                        if (bidx == 10'd46) t2 <= e_rx;
                        if (bidx == 10'd47) root_r <= {e_rx, t2, t1, t0};
                        if (bidx == 10'd450) ptype_r <= e_rx;
                        if (bidx == 10'd454) t0 <= e_rx;
                        if (bidx == 10'd455) t1 <= e_rx;
                        if (bidx == 10'd456) t2 <= e_rx;
                        if (bidx == 10'd457) plba_r <= {e_rx, t2, t1, t0};
                        if (bidx == 10'd510) sig0_r <= e_rx;
                        if (bidx == 10'd511) sig1_r <= e_rx;
                    end
                    DEST_DIR: begin
                        case (bidx[4:0])
                            5'd0: begin
                                if (e_rx == 8'h00) dir_end <= 1'b1;
                                entry_skip <= (e_rx == 8'hE5) ||
                                              (e_rx == 8'h00);
                                name_match <= (e_rx == 8'h53);
                            end
                            5'd1, 5'd2, 5'd3, 5'd4, 5'd5, 5'd6, 5'd7,
                            5'd8, 5'd9, 5'd10: begin
                                if (e_rx != name_ch(bidx[3:0]))
                                    name_match <= 1'b0;
                            end
                            5'd11: begin
                                if (e_rx == 8'h0F || (e_rx & 8'h18) != 8'h00)
                                    entry_skip <= 1'b1;
                            end
                            5'd20: clu_b[23:16] <= e_rx;
                            5'd21: clu_b[31:24] <= e_rx;
                            5'd26: clu_b[7:0] <= e_rx;
                            5'd27: clu_b[15:8] <= e_rx;
                            5'd28: sz_b[7:0] <= e_rx;
                            5'd29: sz_b[15:8] <= e_rx;
                            5'd30: sz_b[23:16] <= e_rx;
                            5'd31: begin
                                if (name_match && !entry_skip) begin
                                    file_found <= 1'b1;
                                    file_clu <= clu_b;
                                    file_size <= {e_rx, sz_b[23:0]};
                                end
                            end
                            default: begin end
                        endcase
                    end
                    DEST_FAT: begin
                        if (bidx[8:0] >= cap_lo && fat_pos < cap_cnt) begin
                            case (fat_pos)
                                3'd0: fat_val[7:0] <= e_rx;
                                3'd1: fat_val[15:8] <= e_rx;
                                3'd2: fat_val[23:16] <= e_rx;
                                default: fat_val[31:24] <= e_rx;
                            endcase
                            fat_pos <= fat_pos + 3'd1;
                        end
                    end
                    DEST_SINK: begin
                        if (strm_cnt < 32'd4) begin
                            if (e_rx == magic_ch(strm_cnt[1:0])) begin
                                if (strm_cnt == 32'd3) begin
                                    magic_ok <= 1'b1;
                                    sink_start <= 1'b1;
                                end
                            end else begin
                                magic_bad <= 1'b1;
                            end
                        end else if (magic_ok) begin
                            byte_valid <= 1'b1;
                            byte_data <= e_rx;
                        end
                        strm_cnt <= strm_cnt + 32'd1;
                    end
                    endcase
                    // ---- バイト消費おわり ----
                    if (bidx == 10'd511) begin
                        crc_cnt <= 2'd0;
                        state <= B_CRC;
                    end else begin
                        bidx <= bidx + 10'd1;
                    end
                end
            end
            B_CRC: begin
                if (!x_pend) begin
                    eng_tx <= 8'hFF; eng_go <= 1'b1; x_pend <= 1'b1;
                end else if (eng_done) begin
                    x_pend <= 1'b0;
                    if (crc_cnt == 2'd1) state <= B_BLKFIN;
                    else crc_cnt <= crc_cnt + 2'd1;
                end
            end
            B_BLKFIN: begin
                cs_assert <= 1'b0;
                if (!x_pend) begin
                    eng_tx <= 8'hFF; eng_go <= 1'b1; x_pend <= 1'b1;
                end else if (eng_done) begin
                    x_pend <= 1'b0;
                    state <= br_ret;
                end
            end
            // ---- FAT マウント ----
            B_MBR: begin
                br_lba <= 32'd0; br_dest <= DEST_B0; br_ret <= B_MBRR;
                state <= B_BLK;
            end
            B_MBRR: begin
                if (br_err) begin
                    state <= B_FAIL;
                end else if (sig0_r != 8'h55 || sig1_r != 8'hAA) begin
                    state <= B_FAIL;
                end else if ((f_b0 == 8'hEB || f_b0 == 8'hE9) &&
                             bps_r == 16'd512 && spc_r != 8'd0) begin
                    part_lba <= 32'd0;      // スーパーフロッピー
                    state <= B_BPBCHK;
                end else if (ptype_r == 8'd0 || plba_r == 32'd0) begin
                    state <= B_FAIL;
                end else begin
                    part_lba <= plba_r;
                    br_lba <= plba_r; br_dest <= DEST_B0;
                    br_ret <= B_BPBR;
                    state <= B_BLK;
                end
            end
            B_BPBR: begin
                if (br_err) state <= B_FAIL;
                else state <= B_BPBCHK;
            end
            B_BPBCHK: begin
                if (bps_r != 16'd512 || spc_r == 8'd0 ||
                    fatsz_r == 32'd0 || nfats_r == 8'd0) begin
                    state <= B_FAIL;
                end else begin
                    case (spc_r)   // spc は 2 の冪だけを受ける
                        8'd1: spc_log <= 3'd0;
                        8'd2: spc_log <= 3'd1;
                        8'd4: spc_log <= 3'd2;
                        8'd8: spc_log <= 3'd3;
                        8'd16: spc_log <= 3'd4;
                        8'd32: spc_log <= 3'd5;
                        8'd64: spc_log <= 3'd6;
                        8'd128: spc_log <= 3'd7;
                        default: spc_log <= 3'd0;
                    endcase
                    if (spc_r == 8'd1 || spc_r == 8'd2 || spc_r == 8'd4 ||
                        spc_r == 8'd8 || spc_r == 8'd16 || spc_r == 8'd32 ||
                        spc_r == 8'd64 || spc_r == 8'd128) begin
                        fat_begin_r <= part_lba + {16'd0, res_r};
                        db_acc <= part_lba + {16'd0, res_r};
                        db_cnt <= nfats_r;
                        state <= B_DBSUM;
                    end else begin
                        state <= B_FAIL;
                    end
                end
            end
            B_DBSUM: begin   // data_begin = fat_begin + nfats*fatsz
                if (db_cnt == 8'd0) begin
                    data_begin_r <= db_acc;
                    cur_clu <= root_r;
                    dir_sec <= 32'd0; guard <= 12'd0;
                    state <= B_DIRSEC;
                end else begin
                    db_acc <= db_acc + fatsz_r;
                    db_cnt <= db_cnt - 8'd1;
                end
            end
            // ---- ルート走査 ----
            B_DIRSEC: begin
                file_found <= 1'b0; dir_end <= 1'b0;
                br_lba <= clu_lba + dir_sec;
                br_dest <= DEST_DIR; br_ret <= B_DIRR;
                state <= B_BLK;
            end
            B_DIRR: begin
                if (br_err) begin
                    state <= B_FAIL;
                end else if (file_found) begin
                    state <= B_FSETUP;
                end else if (dir_end) begin
                    state <= B_FAIL;
                end else if (dir_sec < {24'd0, spc_r} - 32'd1) begin
                    dir_sec <= dir_sec + 32'd1;
                    state <= B_DIRSEC;
                end else begin
                    fat_clu <= cur_clu; fat_ret <= B_DIRNX;
                    state <= B_FAT1;
                end
            end
            B_DIRNX: begin
                if (next_clu >= 32'h0FFFFFF8 || next_clu < 32'd2 ||
                    guard >= 12'd4095) begin
                    state <= B_FAIL;
                end else begin
                    guard <= guard + 12'd1;
                    cur_clu <= next_clu;
                    dir_sec <= 32'd0;
                    state <= B_DIRSEC;
                end
            end
            // ---- FAT 引き（fat_clu → next_clu） ----
            B_FAT1: begin
                fsec_r <= fat_begin_r + (foff32 >> 9);
                fofs_r <= foff32[8:0];
                cap_lo <= foff32[8:0];
                cap_cnt <= (foff32[8:0] <= 9'd508) ? 3'd4 :
                           (3'd4 - (foff32[8:0] - 9'd508));
                fat_pos <= 3'd0; fat_val <= 32'd0;
                br_lba <= fat_begin_r + (foff32 >> 9);
                br_dest <= DEST_FAT; br_ret <= B_FAT1R;
                state <= B_BLK;
            end
            B_FAT1R: begin
                if (br_err) begin
                    state <= B_FAIL;
                end else if (fofs_r <= 9'd508) begin
                    state <= B_FATDONE;
                end else begin
                    cap_lo <= 9'd0;
                    cap_cnt <= fofs_r - 9'd508;
                    br_lba <= fsec_r + 32'd1;
                    br_dest <= DEST_FAT; br_ret <= B_FAT2R;
                    state <= B_BLK;
                end
            end
            B_FAT2R: begin
                if (br_err) state <= B_FAIL;
                else state <= B_FATDONE;
            end
            B_FATDONE: begin
                next_clu <= fat_val & 32'h0FFFFFFF;
                state <= fat_ret;
            end
            // ---- ファイルを流す ----
            B_FSETUP: begin
                s_ok_r <= 1'b0; s_bad_r <= 1'b0;
                strm_cnt <= 32'd0;
                magic_ok <= 1'b0; magic_bad <= 1'b0;
                f_clu <= file_clu; f_sec <= 32'd0; f_total <= 32'd0;
                f_guard <= 32'd0;
                state <= B_FSEC;
            end
            B_FSEC: begin
                br_lba <= f_lba + f_sec;
                br_dest <= DEST_SINK; br_ret <= B_FR;
                state <= B_BLK;
            end
            B_FR: begin
                if (br_err) begin
                    state <= B_FAIL;
                end else if (s_ok_r) begin
                    state <= B_OK;
                end else if (s_bad_r || magic_bad) begin
                    state <= B_FAIL;
                end else if (((f_total + 32'd1) << 9) >= file_size) begin
                    state <= B_FAIL;    // ファイルを使い切った
                end else begin
                    f_total <= f_total + 32'd1;
                    if (f_sec < {24'd0, spc_r} - 32'd1) begin
                        f_sec <= f_sec + 32'd1;
                        state <= B_FSEC;
                    end else begin
                        fat_clu <= f_clu; fat_ret <= B_FNX;
                        state <= B_FAT1;
                    end
                end
            end
            B_FNX: begin
                if (next_clu >= 32'h0FFFFFF8 || next_clu < 32'd2 ||
                    f_guard >= 32'd300) begin
                    state <= B_FAIL;
                end else begin
                    f_guard <= f_guard + 32'd1;
                    f_clu <= next_clu;
                    f_sec <= 32'd0;
                    state <= B_FSEC;
                end
            end
            B_OK: begin
                done_ok <= 1'b1;
                busy <= 1'b0;
                state <= B_IDLE;
            end
            B_FAIL: begin
                cs_assert <= 1'b0;
                done_fail <= 1'b1;
                busy <= 1'b0;
                state <= B_IDLE;
            end
            // ---- コマンド発行（cmd_idx/arg/crc → cmd_r1） ----
            C_SEND: begin
                if (!x_pend) begin
                    case (cmd_step)
                        3'd0: eng_tx <= 8'hFF;
                        3'd1: eng_tx <= {2'b01, cmd_idx};
                        3'd2: eng_tx <= cmd_arg[31:24];
                        3'd3: eng_tx <= cmd_arg[23:16];
                        3'd4: eng_tx <= cmd_arg[15:8];
                        3'd5: eng_tx <= cmd_arg[7:0];
                        default: eng_tx <= cmd_crc;
                    endcase
                    eng_go <= 1'b1; x_pend <= 1'b1;
                end else if (eng_done) begin
                    x_pend <= 1'b0;
                    if (cmd_step == 3'd6) begin
                        poll_cnt <= 8'd0;
                        state <= C_POLL;
                    end else begin
                        cmd_step <= cmd_step + 3'd1;
                    end
                end
            end
            C_POLL: begin
                if (!x_pend) begin
                    eng_tx <= 8'hFF; eng_go <= 1'b1; x_pend <= 1'b1;
                end else if (eng_done) begin
                    x_pend <= 1'b0;
                    if (!e_rx[7]) begin
                        cmd_r1 <= e_rx;
                        state <= cmd_ret;
                    end else if (poll_cnt == 8'd199) begin
                        cmd_r1 <= 8'hFF;
                        state <= cmd_ret;
                    end else begin
                        poll_cnt <= poll_cnt + 8'd1;
                    end
                end
            end
            default: state <= B_IDLE;
            endcase
        end
    end

endmodule

`default_nettype wire
