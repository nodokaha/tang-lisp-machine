// secd_top.v — SECD M2 の SoC トップ（M4：SDRAM ページング対応）。
// cst は secd.cst（tang_sd.cst ＋ SDRAM ピン）。
//
// 起動フロー：リセット後まず SD カードからの起動を試す
// （sd_boot：ルートの SECDIMG.BIN を読んで tlhs_sink へ流す）。
// 成功すればそのまま実行開始。失敗（カードなし／ファイル
// なし／チェックサム不一致）したら M1 の UART 転送待ちに
// フォールバックする。UART 経路：TLHS イメージを UART で
// 受けてヒープに書き、チェックサムが合えばヘッダの S/E/C/D
// を載せて実行開始 → PRINT 出力は UART へ返す → STOP で
// 転送待ちに戻る。チェックサム不一致は '!' を返す。
//
// M4：ヒープの裏側は SDRAM（secd_pager + sdram_ctrl）。転送の
// 開始（sink_start）のたびに pg_reset でページング層を初期化
// する。STOP 後は統計行 "FAULTS <n> WB <n>" を UART へ出す
// （PRINT_STATS=0 で無効化。M2 回帰テストはこちらで回す）。

`default_nettype none

module top #(
    parameter PRINT_STATS = 1,
    parameter NFRAMES = 128,
    parameter HCELLS = 262144
)(
    input clk, output uart_tx, input uart_rx, output led,
    output sd_sck, output sd_mosi, input sd_miso, output sd_cs,
    // SDRAM（TANG_SDRAM モジュール）
    output sdram_clk,
    output sdram_cs, output sdram_ras_n, output sdram_cas_n,
    output sdram_we_n, output [1:0] sdram_ba, output [12:0] sdram_a,
    output [1:0] sdram_dqm, inout [15:0] sdram_dq
);

    // ---- 電源投入リセット（soc.v と同じ作法） ----
    reg [15:0] rst_cnt = 0;
    reg resetn = 0;
    always @(posedge clk) begin
        if (!resetn) begin
            rst_cnt <= rst_cnt + 1'b1;
            if (rst_cnt == 16'hFFFF) resetn <= 1;
        end
    end
    wire rst = ~resetn;

    // ---- UART ----
    wire [7:0] rx_data;
    wire       rx_valid;
    reg        rx_read;
    reg  [7:0] tx_data;
    reg        tx_send;
    wire       tx_busy;

    uart u_uart(
        .clk(clk), .rst(rst), .rx_pin(uart_rx), .tx_pin(uart_tx),
        .rx_data(rx_data), .rx_valid(rx_valid), .rx_read(rx_read),
        .tx_data(tx_data), .tx_send(tx_send), .tx_busy(tx_busy)
    );

    // ---- TLHS シンク（イメージのバイト列→ヒープ書き込み） ----
    reg         sink_start;
    reg         sink_byte_valid;
    reg  [7:0]  sink_byte_data;
    wire        sink_load_we;
    wire [17:0] sink_load_idx;
    wire [31:0] sink_load_car, sink_load_cdr;
    wire [31:0] sink_used, sink_S, sink_E, sink_C, sink_D;
    wire        sink_img_ok, sink_img_bad, sink_hdr_bad;

    tlhs_sink u_sink(
        .clk(clk), .rst(rst),
        .start(sink_start), .byte_valid(sink_byte_valid),
        .byte_data(sink_byte_data),
        .load_we(sink_load_we), .load_idx(sink_load_idx),
        .load_car(sink_load_car), .load_cdr(sink_load_cdr),
        .hdr_used(sink_used), .hdr_S(sink_S), .hdr_E(sink_E),
        .hdr_C(sink_C), .hdr_D(sink_D),
        .img_ok(sink_img_ok), .img_bad(sink_img_bad),
        .hdr_bad(sink_hdr_bad)
    );

    // ---- SD ブート ----
    reg         boot_start;
    wire        boot_busy, boot_done_ok, boot_done_fail;
    wire        boot_sink_start, boot_byte_valid;
    wire [7:0]  boot_byte_data;

    sd_boot u_boot(
        .clk(clk), .rst(rst), .start(boot_start),
        .busy(boot_busy), .done_ok(boot_done_ok),
        .done_fail(boot_done_fail),
        .sink_start(boot_sink_start),
        .byte_valid(boot_byte_valid), .byte_data(boot_byte_data),
        .img_ok(sink_img_ok), .img_bad(sink_img_bad),
        .hdr_bad(sink_hdr_bad),
        .sd_sck(boot_sck), .sd_mosi(boot_mosi), .sd_miso(sd_miso),
        .sd_cs(boot_cs)
    );

    // ---- C3c-2: CPU 用 SD SPI（ピンはブート完了後に切替） ----
    wire        boot_sck, boot_mosi, boot_cs;
    wire        cpu_sck, cpu_mosi;
    wire        cpu_sd_cs_assert, cpu_sd_fast, cpu_sd_start;
    wire [7:0]  cpu_sd_tx;
    wire        cpu_sd_done;
    wire [7:0]  cpu_sd_rx;
    reg         sd_own_cpu;
    assign sd_sck = sd_own_cpu ? cpu_sck : boot_sck;
    assign sd_mosi = sd_own_cpu ? cpu_mosi : boot_mosi;
    assign sd_cs = sd_own_cpu ? ~cpu_sd_cs_assert : boot_cs;

    sd_spi u_sd_spi(
        .clk(clk), .rst(rst), .start(cpu_sd_start),
        .tx(cpu_sd_tx), .fast(cpu_sd_fast),
        .done(cpu_sd_done), .rx(cpu_sd_rx),
        .sck(cpu_sck), .mosi(cpu_mosi), .miso(sd_miso)
    );

    // ---- SDRAM コントローラ（M4） ----
    wire        sd_cmd_valid, sd_cmd_wr, sd_cmd_accept, sd_cmd_done;
    wire [24:0] sd_cmd_addr;
    wire [15:0] sd_cmd_wdata, sd_rd_data;
    wire        sd_init_done;

    assign sdram_clk = ~clk;

    sdram_ctrl u_sdram(
        .clk(clk), .rst_n(resetn),
        .cmd_valid(sd_cmd_valid), .cmd_wr(sd_cmd_wr),
        .cmd_addr(sd_cmd_addr), .cmd_wdata(sd_cmd_wdata),
        .cmd_accept(sd_cmd_accept), .cmd_done(sd_cmd_done),
        .rd_data(sd_rd_data), .init_done(sd_init_done),
        .sdram_cs(sdram_cs), .sdram_ras_n(sdram_ras_n),
        .sdram_cas_n(sdram_cas_n), .sdram_we_n(sdram_we_n),
        .sdram_ba(sdram_ba), .sdram_a(sdram_a),
        .sdram_dqm(sdram_dqm), .sdram_dq(sdram_dq)
    );

    // ---- SECD CPU ----
    reg         cpu_start;
    wire        cpu_running, cpu_halted, cpu_err;
    wire [31:0] cpu_trans /* verilator public */;
    wire [31:0] cpu_faults, cpu_wb;
    wire        cpu_load_overflow;
    wire        print_valid;
    wire [7:0]  print_char;
    wire        cpu_in_ack;

    secd_cpu #(.NFRAMES(NFRAMES), .HCELLS(HCELLS)) u_cpu(
        .clk(clk), .rst(rst),
        .load_we(sink_load_we), .load_idx(sink_load_idx),
        .load_car(sink_load_car), .load_cdr(sink_load_cdr),
        .pg_reset(sink_start), .load_busy(), .load_overflow(cpu_load_overflow),
        .start(cpu_start),
        .in_S(sink_S), .in_E(sink_E), .in_C(sink_C), .in_D(sink_D),
        .in_HP(sink_used[17:0]),
        .running(cpu_running), .halted(cpu_halted), .err(cpu_err),
        .trans_count(cpu_trans),
        .gc_count(), .gc_freed(),
        .fault_count(cpu_faults), .evict_count(), .wb_count(cpu_wb),
        .reg_S(), .reg_E(), .reg_C(), .reg_D(),
        .print_valid(print_valid), .print_char(print_char),
        .print_ready(~tx_busy),
        .in_valid(rx_valid), .in_data(rx_data), .in_ack(cpu_in_ack),
        .sd_cs_assert(cpu_sd_cs_assert), .sd_fast(cpu_sd_fast),
        .sd_start(cpu_sd_start), .sd_tx(cpu_sd_tx),
        .sd_done(cpu_sd_done), .sd_rx(cpu_sd_rx),
        .sd_cmd_valid(sd_cmd_valid), .sd_cmd_wr(sd_cmd_wr),
        .sd_cmd_addr(sd_cmd_addr), .sd_cmd_wdata(sd_cmd_wdata),
        .sd_cmd_accept(sd_cmd_accept), .sd_cmd_done(sd_cmd_done),
        .sd_rd_data(sd_rd_data), .sd_init_done(sd_init_done),
        .dbg_idx(18'd0), .dbg_car(), .dbg_cdr()
    );

    assign led = cpu_running;

    // ---- 統計行プリンタ（M4） ----
    // STOP 後に "FAULTS <faults> WB <wb>\n" を出す。10 進変換は
    // double-dabble（32 サイクル）。
    reg [2:0]  st_phase;   // 0 lit1, 1 cvt1, 2 dig1, 3 lit2, 4 cvt2, 5 dig2, 6 nl
    reg [3:0]  st_idx;
    reg [39:0] st_bcd;
    reg [31:0] st_bin;
    reg [5:0]  st_cvt;
    reg [3:0]  st_dig;
    reg        st_started;

    function [39:0] dabble;
        input [39:0] b;
        input        bit_in;
        reg [39:0] t;
        integer i;
        begin
            t = b;
            for (i = 0; i < 10; i = i + 1)
                if (t[i*4 +: 4] >= 4'd5) t[i*4 +: 4] = t[i*4 +: 4] + 4'd3;
            dabble = {t[38:0], bit_in};
        end
    endfunction

    function [7:0] lit_char;
        input [2:0] ph;
        input [3:0] i;
        begin
            if (ph == 3'd0) begin
                case (i)
                    4'd0: lit_char = "F";
                    4'd1: lit_char = "A";
                    4'd2: lit_char = "U";
                    4'd3: lit_char = "L";
                    4'd4: lit_char = "T";
                    4'd5: lit_char = "S";
                    default: lit_char = " ";
                endcase
            end else begin
                case (i)
                    4'd0: lit_char = " ";
                    4'd1: lit_char = "W";
                    4'd2: lit_char = "B";
                    default: lit_char = " ";
                endcase
            end
        end
    endfunction

    wire [3:0] st_digit = st_bcd[st_dig*4 +: 4];
    wire st_last_lit = (st_phase == 3'd0) ? (st_idx == 4'd6) : (st_idx == 4'd3);

    // 送信ハンドシェイク：tx_busy は tx_send の翌サイクルに
    // 立つため、!tx_busy だけ見て次々送ると 1 文字おきに
    // UART に無視されて落ちる。送る→busy を見る→busy が
    // 落ちるのを見る、の 2 段待ちで 1 文字ずつ確実に送る。
    reg [1:0]  st_hs;       // 0=送信可, 1=busy 立ち上がり待ち, 2=立ち下がり待ち
    reg        st_hs_done;  // 送信完了の 1 サイクルパルス
    wire st_skip = (st_phase == 3'd2 || st_phase == 3'd5)
                   && !st_started && st_digit == 4'd0 && st_dig != 4'd0;
    wire st_want = ((st_phase == 3'd0 || st_phase == 3'd3)
                    || ((st_phase == 3'd2 || st_phase == 3'd5) && !st_skip)
                    || st_phase == 3'd6);
    wire [7:0] st_want_ch = (st_phase == 3'd0 || st_phase == 3'd3)
                            ? lit_char(st_phase, st_idx)
                            : (st_phase == 3'd6) ? 8'd10
                            : 8'd48 + {4'd0, st_digit};

    // ---- トップ FSM ----
    // T_BOOT=0, T_UART=1（マジック狩り）, T_FEED=2, T_FAIL=3,
    // T_RUN=4, T_STATS=5（M4 の統計行）
    localparam T_BOOT = 3'd0, T_UART = 3'd1, T_FEED = 3'd2,
               T_FAIL = 3'd3, T_RUN = 3'd4, T_STATS = 3'd5;

    reg [2:0]  tstate /* verilator public */;
    reg [1:0]  midx;
    reg        boot_started;
    // T_RUN の退出判定用：cpu_start を出した直後のサイクルでは
    // CPU の halted がまだ 1（前回の停止の残り）なので、それを
    // 見て即退出すると PRINT が転送されなくなる。走行
    // （cpu_running）を一度観測してから halted で退出する。
    reg        run_seen;

    wire [7:0] magic_b = (midx == 2'd0) ? 8'h54 :   // 'T'
                         (midx == 2'd1) ? 8'h4C :   // 'L'
                         (midx == 2'd2) ? 8'h48 :   // 'H'
                                          8'h53;    // 'S'
    // rx_valid は rx_read の翌サイクルまで落ちないので、二重取りを防ぐ
    wire       rx_take = rx_valid && !rx_read;

    always @(posedge clk) begin
        if (rst) begin
            tstate <= T_BOOT; midx <= 2'd0; boot_started <= 1'b0;
            sd_own_cpu <= 1'b0;
            run_seen <= 1'b0;
            rx_read <= 1'b0; tx_send <= 1'b0; tx_data <= 8'd0;
            cpu_start <= 1'b0; boot_start <= 1'b0;
            sink_start <= 1'b0; sink_byte_valid <= 1'b0;
            sink_byte_data <= 8'd0;
            st_phase <= 3'd0; st_idx <= 4'd0; st_bcd <= 40'd0;
            st_bin <= 32'd0; st_cvt <= 6'd0; st_dig <= 4'd0;
            st_started <= 1'b0; st_hs <= 2'd0; st_hs_done <= 1'b0;
        end else begin
            rx_read <= 1'b0;
            tx_send <= 1'b0;
            st_hs_done <= 1'b0;
            cpu_start <= 1'b0;
            boot_start <= 1'b0;
            sink_start <= 1'b0;
            sink_byte_valid <= 1'b0;
            case (tstate)
            T_BOOT: begin
                if (!boot_started) begin
                    boot_start <= 1'b1;
                    boot_started <= 1'b1;
                end
                // SD からのバイト列はそのままシンクへ
                sink_start <= boot_sink_start;
                sink_byte_valid <= boot_byte_valid;
                sink_byte_data <= boot_byte_data;
                if (boot_done_ok) begin
                    if (cpu_load_overflow) begin
                        // Cells were dropped during the load: never
                        // start the CPU on a holed heap. Fall back
                        // to UART hunting instead (2026-12-08).
                        sd_own_cpu <= 1'b1;
                        tstate <= T_UART;
                    end else begin
                        cpu_start <= 1'b1;
                        run_seen <= 1'b0;
                        sd_own_cpu <= 1'b1;
                        tstate <= T_RUN;
                    end
                end else if (boot_done_fail) begin
                    sd_own_cpu <= 1'b1;
                    tstate <= T_UART;
                end
            end
            T_UART: begin
                if (rx_take) begin
                    rx_read <= 1'b1;
                    if (rx_data == magic_b) begin
                        if (midx == 2'd3) begin
                            midx <= 2'd0;
                            sink_start <= 1'b1;
                            tstate <= T_FEED;
                        end else begin
                            midx <= midx + 2'd1;
                        end
                    end else begin
                        midx <= (rx_data == 8'h54) ? 2'd1 : 2'd0;
                    end
                end
            end
            T_FEED: begin
                if (rx_take) begin
                    rx_read <= 1'b1;
                    sink_byte_valid <= 1'b1;
                    sink_byte_data <= rx_data;
                end
                if (sink_img_ok) begin
                    if (cpu_load_overflow) begin
                        // Same guard as the SD path: a load that
                        // dropped cells is a failed load ('!').
                        tstate <= T_FAIL;
                    end else begin
                        cpu_start <= 1'b1;
                        run_seen <= 1'b0;
                        tstate <= T_RUN;
                    end
                end else if (sink_img_bad) begin
                    tstate <= T_FAIL;
                end else if (sink_hdr_bad) begin
                    tstate <= T_UART;   // M1 と同じく黙って狩りに戻る
                end
            end
            T_FAIL: begin
                if (!tx_busy) begin
                    tx_data <= 8'h21;   // '!'
                    tx_send <= 1'b1;
                    tstate <= T_UART;
                end
            end
            T_RUN: begin
                if (print_valid && !tx_busy) begin
                    tx_data <= print_char;
                    tx_send <= 1'b1;
                end
                // C3b：実行中は UART の受信バイトを CPU の
                // GETCHAR へ渡す（ack で保持レジスタを空ける）。
                rx_read <= cpu_in_ack;
                if (cpu_running) run_seen <= 1'b1;
                if (run_seen && cpu_halted) begin
                    if (PRINT_STATS) begin
                        st_phase <= 3'd0; st_idx <= 4'd0; st_hs <= 2'd0;
                        tstate <= T_STATS;
                    end else begin
                        tstate <= T_UART;
                    end
                end
            end
            T_STATS: begin
                // ---- 送信ハンドシェイク ----
                st_hs_done <= 1'b0;
                case (st_hs)
                2'd0: if (st_want && !tx_busy && !st_hs_done) begin
                          tx_data <= st_want_ch;
                          tx_send <= 1'b1;
                          st_hs <= 2'd1;
                      end
                2'd1: if (tx_busy) st_hs <= 2'd2;
                default: if (!tx_busy) begin
                          st_hs <= 2'd0;
                          st_hs_done <= 1'b1;
                      end
                endcase
                // ---- フェーズ進行 ----
                case (st_phase)
                3'd0, 3'd3: begin   // リテラル "FAULTS " / " WB "
                    if (st_hs_done) begin
                        if (st_last_lit) begin
                            st_idx <= 4'd0;
                            st_phase <= st_phase + 3'd1;
                            st_bin <= (st_phase == 3'd0) ? cpu_faults : cpu_wb;
                            st_bcd <= 40'd0; st_cvt <= 6'd0;
                        end else begin
                            st_idx <= st_idx + 4'd1;
                        end
                    end
                end
                3'd1, 3'd4: begin   // double-dabble 変換
                    st_bcd <= dabble(st_bcd, st_bin[31]);
                    st_bin <= {st_bin[30:0], 1'b0};
                    if (st_cvt == 6'd31) begin
                        st_phase <= st_phase + 3'd1;
                        st_dig <= 4'd9; st_started <= 1'b0;
                    end else begin
                        st_cvt <= st_cvt + 6'd1;
                    end
                end
                3'd2, 3'd5: begin   // 数字（先行ゼロ抑制）
                    if (st_skip) begin
                        if (st_hs == 2'd0) st_dig <= st_dig - 4'd1;
                    end else if (st_hs_done) begin
                        st_started <= 1'b1;
                        if (st_dig == 4'd0) begin
                            st_phase <= st_phase + 3'd1;
                            st_idx <= 4'd0;
                        end else begin
                            st_dig <= st_dig - 4'd1;
                        end
                    end
                end
                default: begin      // 3'd6: 改行
                    if (st_hs_done) tstate <= T_UART;
                end
                endcase
            end
            default: tstate <= T_UART;
            endcase
        end
    end

endmodule

`default_nettype wire
