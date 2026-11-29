// ili9341.v -- ILI9341 初期化 + テストパターン生成（純粋 FSM、CPU なし）
//
// 流れ:
//   1. 電源安定待ち → SWRESET(0x01) → 150ms 待ち
//   2. 定番の初期化コマンド列（Adafruit ILI9341 initcmd と同等）
//      COLMOD(0x3A)=0x55 (RGB565), MADCTL(0x36)=0x08 (BGR)
//   3. SLPOUT(0x11) → 120ms 待ち → DISPON(0x29)
//   4. CASET/RASET で全画面ウィンドウ → RAMWR(0x2C) で
//      8 色縦バー（白・黄・シアン・緑・マゼンタ・赤・青・黒、各 30px 幅）を
//      240*320*2 バイト一括転送して静止画として保持する。
//
// SPI: モード 0、MSB first、SCL = 50MHz/4 = 12.5MHz。
// パネルは SCL の立ち上がりで SDI をサンプルするので、
// MOSI は SCL の立ち下がり側で変化させる。
`default_nettype none

module ili9341 #(
    parameter integer CYCLES_PER_MS = 50000   // 50 MHz クロック前提
) (
    input  wire clk,
    input  wire rst_n,
    output reg  spi_cs_n,
    output wire spi_clk,
    output wire spi_mosi,
    output reg  spi_dc,
    input  wire        uniform,     // 1 のとき全面 fill_color で塗る
    input  wire [15:0] fill_color
);

    // ----------------------------------------------------------------
    // SPI バイトエンジン（12.5 MHz、モード 0、MSB first）
    //   phase 0,1: SCL=0 / phase 2,3: SCL=1。各ビット 4 サイクル。
    //   シフトは phase 3→0 の境界（SCL 立ち下がり側）で行う。
    // ----------------------------------------------------------------
    reg        eng_start;
    reg  [7:0] eng_byte;
    reg        eng_dc;
    reg        eng_busy_r;
    reg  [7:0] shreg;
    reg  [2:0] bit_cnt;
    reg  [1:0] phase;

    assign spi_clk  = eng_busy_r & phase[1];
    assign spi_mosi = shreg[7];

    // FSM 側の「送信中」判定。eng_start は 1 サイクル遅れてエンジンに届くので、
    // start パルスの出ているサイクルも送信中として扱い、取りこぼしを防ぐ。
    wire eng_active = eng_busy_r | eng_start;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            eng_busy_r <= 1'b0;
            shreg      <= 8'h00;
            bit_cnt    <= 3'd0;
            phase      <= 2'd0;
            spi_dc     <= 1'b0;
        end else if (eng_start && !eng_busy_r) begin
            eng_busy_r <= 1'b1;
            shreg      <= eng_byte;
            bit_cnt    <= 3'd0;
            phase      <= 2'd0;
            spi_dc     <= eng_dc;
        end else if (eng_busy_r) begin
            if (phase == 2'd3) begin
                phase <= 2'd0;
                if (bit_cnt == 3'd7) begin
                    eng_busy_r <= 1'b0;
                end else begin
                    shreg   <= {shreg[6:0], 1'b0};
                    bit_cnt <= bit_cnt + 3'd1;
                end
            end else begin
                phase <= phase + 2'd1;
            end
        end
    end

    // ----------------------------------------------------------------
    // 初期化シーケンス ROM
    //   10bit ワード: [9:8]=op, [7:0]=arg
    //   op 0: コマンド送信 (D/C=0) / op 1: データ送信 (D/C=1)
    //   op 2: arg ミリ秒待ち     / op 3: CS を上げる（トランザクション区切り）
    // ----------------------------------------------------------------
    localparam [1:0] OP_CMD   = 2'd0;
    localparam [1:0] OP_DATA  = 2'd1;
    localparam [1:0] OP_DELAY = 2'd2;
    localparam [1:0] OP_CSUP  = 2'd3;

    localparam integer ROM_LEN = 113;

    function [9:0] rom;
        input [6:0] idx;
        begin
            case (idx)
                // 電源安定待ち → ソフトリセット
                7'd0:   rom = {OP_DELAY, 8'd20};
                7'd1:   rom = {OP_CMD,   8'h01};   // SWRESET
                7'd2:   rom = {OP_CSUP,  8'h00};
                7'd3:   rom = {OP_DELAY, 8'd150};
                // 電源・駆動系（Adafruit initcmd と同値）
                7'd4:   rom = {OP_CMD,   8'hEF};
                7'd5:   rom = {OP_DATA,  8'h03};
                7'd6:   rom = {OP_DATA,  8'h80};
                7'd7:   rom = {OP_DATA,  8'h02};
                7'd8:   rom = {OP_CSUP,  8'h00};
                7'd9:   rom = {OP_CMD,   8'hCF};
                7'd10:  rom = {OP_DATA,  8'h00};
                7'd11:  rom = {OP_DATA,  8'hC1};
                7'd12:  rom = {OP_DATA,  8'h30};
                7'd13:  rom = {OP_CSUP,  8'h00};
                7'd14:  rom = {OP_CMD,   8'hED};
                7'd15:  rom = {OP_DATA,  8'h64};
                7'd16:  rom = {OP_DATA,  8'h03};
                7'd17:  rom = {OP_DATA,  8'h12};
                7'd18:  rom = {OP_DATA,  8'h81};
                7'd19:  rom = {OP_CSUP,  8'h00};
                7'd20:  rom = {OP_CMD,   8'hE8};
                7'd21:  rom = {OP_DATA,  8'h85};
                7'd22:  rom = {OP_DATA,  8'h00};
                7'd23:  rom = {OP_DATA,  8'h78};
                7'd24:  rom = {OP_CSUP,  8'h00};
                7'd25:  rom = {OP_CMD,   8'hCB};
                7'd26:  rom = {OP_DATA,  8'h39};
                7'd27:  rom = {OP_DATA,  8'h2C};
                7'd28:  rom = {OP_DATA,  8'h00};
                7'd29:  rom = {OP_DATA,  8'h34};
                7'd30:  rom = {OP_DATA,  8'h02};
                7'd31:  rom = {OP_CSUP,  8'h00};
                7'd32:  rom = {OP_CMD,   8'hF7};
                7'd33:  rom = {OP_DATA,  8'h20};
                7'd34:  rom = {OP_CSUP,  8'h00};
                7'd35:  rom = {OP_CMD,   8'hEA};
                7'd36:  rom = {OP_DATA,  8'h00};
                7'd37:  rom = {OP_DATA,  8'h00};
                7'd38:  rom = {OP_CSUP,  8'h00};
                7'd39:  rom = {OP_CMD,   8'hC0};   // PWCTR1
                7'd40:  rom = {OP_DATA,  8'h23};
                7'd41:  rom = {OP_CSUP,  8'h00};
                7'd42:  rom = {OP_CMD,   8'hC1};   // PWCTR2
                7'd43:  rom = {OP_DATA,  8'h10};
                7'd44:  rom = {OP_CSUP,  8'h00};
                7'd45:  rom = {OP_CMD,   8'hC5};   // VMCTR1
                7'd46:  rom = {OP_DATA,  8'h3E};
                7'd47:  rom = {OP_DATA,  8'h28};
                7'd48:  rom = {OP_CSUP,  8'h00};
                7'd49:  rom = {OP_CMD,   8'hC7};   // VMCTR2
                7'd50:  rom = {OP_DATA,  8'h86};
                7'd51:  rom = {OP_CSUP,  8'h00};
                7'd52:  rom = {OP_CMD,   8'h36};   // MADCTL: BGR のみ (MX は実機で左右反転したため外した)
                7'd53:  rom = {OP_DATA,  8'h08};
                7'd54:  rom = {OP_CSUP,  8'h00};
                7'd55:  rom = {OP_CMD,   8'h3A};   // COLMOD: RGB565
                7'd56:  rom = {OP_DATA,  8'h55};
                7'd57:  rom = {OP_CSUP,  8'h00};
                7'd58:  rom = {OP_CMD,   8'hB1};   // FRMCTR1
                7'd59:  rom = {OP_DATA,  8'h00};
                7'd60:  rom = {OP_DATA,  8'h18};
                7'd61:  rom = {OP_CSUP,  8'h00};
                7'd62:  rom = {OP_CMD,   8'hB6};   // DFUNCTR
                7'd63:  rom = {OP_DATA,  8'h08};
                7'd64:  rom = {OP_DATA,  8'h82};
                7'd65:  rom = {OP_DATA,  8'h27};
                7'd66:  rom = {OP_CSUP,  8'h00};
                7'd67:  rom = {OP_CMD,   8'hF2};   // 3Gamma 機能オフ
                7'd68:  rom = {OP_DATA,  8'h00};
                7'd69:  rom = {OP_CSUP,  8'h00};
                7'd70:  rom = {OP_CMD,   8'h26};   // GAMMASET
                7'd71:  rom = {OP_DATA,  8'h01};
                7'd72:  rom = {OP_CSUP,  8'h00};
                7'd73:  rom = {OP_CMD,   8'hE0};   // 正ガンマ補正
                7'd74:  rom = {OP_DATA,  8'h0F};
                7'd75:  rom = {OP_DATA,  8'h31};
                7'd76:  rom = {OP_DATA,  8'h2B};
                7'd77:  rom = {OP_DATA,  8'h0C};
                7'd78:  rom = {OP_DATA,  8'h0E};
                7'd79:  rom = {OP_DATA,  8'h08};
                7'd80:  rom = {OP_DATA,  8'h4E};
                7'd81:  rom = {OP_DATA,  8'hF1};
                7'd82:  rom = {OP_DATA,  8'h37};
                7'd83:  rom = {OP_DATA,  8'h07};
                7'd84:  rom = {OP_DATA,  8'h10};
                7'd85:  rom = {OP_DATA,  8'h03};
                7'd86:  rom = {OP_DATA,  8'h0E};
                7'd87:  rom = {OP_DATA,  8'h09};
                7'd88:  rom = {OP_DATA,  8'h00};
                7'd89:  rom = {OP_CSUP,  8'h00};
                7'd90:  rom = {OP_CMD,   8'hE1};   // 負ガンマ補正
                7'd91:  rom = {OP_DATA,  8'h00};
                7'd92:  rom = {OP_DATA,  8'h0E};
                7'd93:  rom = {OP_DATA,  8'h14};
                7'd94:  rom = {OP_DATA,  8'h03};
                7'd95:  rom = {OP_DATA,  8'h11};
                7'd96:  rom = {OP_DATA,  8'h07};
                7'd97:  rom = {OP_DATA,  8'h31};
                7'd98:  rom = {OP_DATA,  8'hC1};
                7'd99:  rom = {OP_DATA,  8'h48};
                7'd100: rom = {OP_DATA,  8'h08};
                7'd101: rom = {OP_DATA,  8'h0F};
                7'd102: rom = {OP_DATA,  8'h0C};
                7'd103: rom = {OP_DATA,  8'h31};
                7'd104: rom = {OP_DATA,  8'h36};
                7'd105: rom = {OP_DATA,  8'h0F};
                7'd106: rom = {OP_CSUP,  8'h00};
                // スリープ解除 → 表示オン
                7'd107: rom = {OP_CMD,   8'h11};   // SLPOUT
                7'd108: rom = {OP_CSUP,  8'h00};
                7'd109: rom = {OP_DELAY, 8'd120};
                7'd110: rom = {OP_CMD,   8'h29};   // DISPON
                7'd111: rom = {OP_CSUP,  8'h00};
                7'd112: rom = {OP_DELAY, 8'd20};
                default: rom = {OP_CSUP, 8'h00};
            endcase
        end
    endfunction

    // ----------------------------------------------------------------
    // 色バーの色テーブル（RGB565）
    // ----------------------------------------------------------------
    function [15:0] bar_color;
        input [2:0] b;
        begin
            case (b)
                3'd0:    bar_color = 16'hFFFF;  // 白
                3'd1:    bar_color = 16'hFFE0;  // 黄
                3'd2:    bar_color = 16'h07FF;  // シアン
                3'd3:    bar_color = 16'h07E0;  // 緑
                3'd4:    bar_color = 16'hF81F;  // マゼンタ
                3'd5:    bar_color = 16'hF800;  // 赤
                3'd6:    bar_color = 16'h001F;  // 青
                default: bar_color = 16'h0000;  // 黒
            endcase
        end
    endfunction

    // ----------------------------------------------------------------
    // メイン FSM
    // ----------------------------------------------------------------
    localparam [3:0] ST_OP       = 4'd0;
    localparam [3:0] ST_SENDWAIT = 4'd2;
    localparam [3:0] ST_DELAY    = 4'd3;
    localparam [3:0] ST_CSUP     = 4'd4;
    localparam [3:0] ST_DSTEP    = 4'd5;
    localparam [3:0] ST_DSEND    = 4'd6;
    localparam [3:0] ST_DWAIT    = 4'd7;
    localparam [3:0] ST_DCSUP    = 4'd8;
    localparam [3:0] ST_DONE     = 4'd9;

    reg [3:0]  state;
    reg [6:0]  pc;
    reg [31:0] wait_cnt;
    reg [7:0]  ms_cnt;      // 遅延用ミリ秒カウンタ
    reg [31:0] prescale;    // 1ms プリスケーラ

    wire [9:0] cur_op   = rom(pc);
    wire [1:0] cur_kind = cur_op[9:8];
    wire [7:0] cur_arg  = cur_op[7:0];
    wire       last_op  = (pc == ROM_LEN - 1);

    // 描画フェーズのステップとピクセル座標
    reg [4:0]  dstep;
    reg [7:0]  px_x;      // 0..239
    reg [8:0]  px_y;      // 0..319
    reg [4:0]  bar_pos;   // バー内の位置 0..29
    reg [2:0]  bar_idx;
    wire [15:0] pix_word = uniform ? fill_color : bar_color(bar_idx);
    wire       last_pixel = (px_x == 8'd239) && (px_y == 9'd319);

    // 描画ステップのデコード: {送信するか, D/C, バイト}
    reg        d_valid;
    reg        d_dc;
    reg  [7:0] d_byte;
    always @* begin
        d_valid = 1'b1;
        d_dc    = 1'b1;
        d_byte  = 8'h00;
        case (dstep)
            5'd0:  begin d_dc = 1'b0; d_byte = 8'h2A; end  // CASET
            5'd1:  d_byte = 8'h00;
            5'd2:  d_byte = 8'h00;
            5'd3:  d_byte = 8'h00;
            5'd4:  d_byte = 8'hEF;                        // 列 0..239
            5'd5:  d_valid = 1'b0;                        // CS up
            5'd6:  begin d_dc = 1'b0; d_byte = 8'h2B; end  // RASET
            5'd7:  d_byte = 8'h00;
            5'd8:  d_byte = 8'h00;
            5'd9:  d_byte = 8'h01;
            5'd10: d_byte = 8'h3F;                        // 行 0..319
            5'd11: d_valid = 1'b0;                        // CS up
            5'd12: begin d_dc = 1'b0; d_byte = 8'h2C; end  // RAMWR
            5'd13: d_byte = pix_word[15:8];               // ピクセル上位
            5'd14: d_byte = pix_word[7:0];                // ピクセル下位
            5'd15: d_valid = 1'b0;                        // CS up → 完了
            default: d_valid = 1'b0;
        endcase
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state     <= ST_OP;
            pc        <= 7'd0;
            wait_cnt  <= 32'd0;
            ms_cnt    <= 8'd0;
            prescale  <= 32'd0;
            spi_cs_n  <= 1'b1;
            eng_start <= 1'b0;
            eng_byte  <= 8'h00;
            eng_dc    <= 1'b0;
            dstep     <= 5'd0;
            px_x      <= 8'd0;
            px_y      <= 9'd0;
            bar_pos   <= 5'd0;
            bar_idx   <= 3'd0;
        end else begin
            eng_start <= 1'b0;   // デフォルトは 1 サイクルパルス
            case (state)
                // ---- ROM シーケンス ----
                ST_OP: begin
                    case (cur_kind)
                        OP_CMD, OP_DATA: begin
                            spi_cs_n  <= 1'b0;
                            eng_byte  <= cur_arg;
                            eng_dc    <= (cur_kind == OP_DATA);
                            eng_start <= 1'b1;
                            state     <= ST_SENDWAIT;
                        end
                        OP_DELAY: begin
                            // 乗算器を避け、1ms プリスケーラ + ms カウンタで待つ
                            ms_cnt   <= cur_arg;
                            prescale <= CYCLES_PER_MS - 1;
                            state    <= ST_DELAY;
                        end
                        default: begin  // OP_CSUP
                            spi_cs_n <= 1'b1;
                            wait_cnt <= 32'd64;   // 約 1.3us の CS ハイ期間
                            state    <= ST_CSUP;
                        end
                    endcase
                end
                ST_SENDWAIT: begin
                    if (!eng_active) begin
                        if (last_op) begin
                            dstep <= 5'd0;
                            state <= ST_DSTEP;
                        end else begin
                            pc    <= pc + 7'd1;
                            state <= ST_OP;
                        end
                    end
                end
                ST_DELAY: begin
                    if (ms_cnt == 8'd0) begin
                        if (last_op) begin
                            dstep <= 5'd0;
                            state <= ST_DSTEP;
                        end else begin
                            pc    <= pc + 7'd1;
                            state <= ST_OP;
                        end
                    end else if (prescale == 32'd0) begin
                        prescale <= CYCLES_PER_MS - 1;
                        ms_cnt   <= ms_cnt - 8'd1;
                    end else begin
                        prescale <= prescale - 32'd1;
                    end
                end
                ST_CSUP: begin
                    if (wait_cnt == 32'd0) begin
                        pc    <= pc + 7'd1;
                        state <= ST_OP;
                    end else begin
                        wait_cnt <= wait_cnt - 32'd1;
                    end
                end
                // ---- 描画フェーズ ----
                ST_DSTEP: begin
                    if (d_valid) begin
                        spi_cs_n  <= 1'b0;
                        eng_byte  <= d_byte;
                        eng_dc    <= d_dc;
                        eng_start <= 1'b1;
                        state     <= ST_DWAIT;
                    end else begin
                        spi_cs_n <= 1'b1;
                        wait_cnt <= 32'd64;
                        state    <= ST_DCSUP;
                    end
                end
                ST_DWAIT: begin
                    if (!eng_active) begin
                        if (dstep == 5'd14) begin
                            // 1 ピクセル完了 → 座標を進める
                            if (last_pixel) begin
                                dstep <= 5'd15;
                            end else begin
                                dstep <= 5'd13;
                                if (px_x == 8'd239) begin
                                    px_x    <= 8'd0;
                                    px_y    <= px_y + 9'd1;
                                    bar_pos <= 5'd0;
                                    bar_idx <= 3'd0;
                                end else begin
                                    px_x <= px_x + 8'd1;
                                    if (bar_pos == 5'd29) begin
                                        bar_pos <= 5'd0;
                                        bar_idx <= bar_idx + 3'd1;
                                    end else begin
                                        bar_pos <= bar_pos + 5'd1;
                                    end
                                end
                            end
                        end else begin
                            dstep <= dstep + 5'd1;
                        end
                        state <= ST_DSTEP;
                    end
                end
                ST_DCSUP: begin
                    if (wait_cnt == 32'd0) begin
                        if (dstep == 5'd15) begin
                            state <= ST_DONE;
                        end else begin
                            dstep <= dstep + 5'd1;
                            state <= ST_DSTEP;
                        end
                    end else begin
                        wait_cnt <= wait_cnt - 32'd1;
                    end
                end
                ST_DONE: begin
                    spi_cs_n <= 1'b1;
                    state    <= ST_DONE;   // GRAM が保持するので描き直し不要
                end
                default: state <= ST_OP;
            endcase
        end
    end

endmodule

`default_nettype wire
