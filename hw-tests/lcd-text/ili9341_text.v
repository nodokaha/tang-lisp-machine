// ili9341_text.v -- ILI9341 初期化 + 文字グリッド描画 (横長 320x240)
//
// ../lcd/ili9341.v (実機実績のある初期化列と SPI エンジン) を土台に、
// 描画フェーズを差し替えたもの:
//   - MADCTL は MV|BGR = 0x28 (横長)。実績版との差はこの 1 バイトだけ。
//   - ウィンドウは CASET 0..319 / RASET 0..239 の全面。
//   - ピクセルは外部 (トップ) が pix_x/pix_y を見て pix_color で返す。
//     描画は連続リフレッシュ (1 フレーム描き終わったら先頭から)。
//   - グリッド RAM は同期読みで 1 サイクル遅れるため、ピクセル境界に
//     ST_DPREP を 1 サイクル挟んで色を確定させる。
//
// SPI: モード 0、MSB first、SCL = 50MHz/4 = 12.5MHz (実績版と同じ)。
`default_nettype none

module ili9341_text #(
    parameter integer CYCLES_PER_MS = 50000   // 50 MHz クロック前提
) (
    input  wire        clk,
    input  wire        rst_n,
    output reg         spi_cs_n,
    output wire        spi_clk,
    output wire        spi_mosi,
    output reg         spi_dc,
    output wire [8:0]  pix_x,      // 0..319
    output wire [7:0]  pix_y,      // 0..239
    input  wire [15:0] pix_color
);

    // ----------------------------------------------------------------
    // SPI バイトエンジン (../lcd/ili9341.v と同一)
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
    // 初期化シーケンス ROM (../lcd/ili9341.v と同一列。
    // ただし MADCTL のデータだけ 0x08 → 0x28 (MV 追加で横長) に変更)
    //   10bit ワード: [9:8]=op, [7:0]=arg
    //   op 0: コマンド / op 1: データ / op 2: ms 待ち / op 3: CS up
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
                7'd0:   rom = {OP_DELAY, 8'd20};
                7'd1:   rom = {OP_CMD,   8'h01};   // SWRESET
                7'd2:   rom = {OP_CSUP,  8'h00};
                7'd3:   rom = {OP_DELAY, 8'd150};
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
                7'd52:  rom = {OP_CMD,   8'h36};   // MADCTL: MV|BGR (横長)
                7'd53:  rom = {OP_DATA,  8'h28};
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
                7'd67:  rom = {OP_CMD,   8'hF2};
                7'd68:  rom = {OP_DATA,  8'h00};
                7'd69:  rom = {OP_CSUP,  8'h00};
                7'd70:  rom = {OP_CMD,   8'h26};   // GAMMASET
                7'd71:  rom = {OP_DATA,  8'h01};
                7'd72:  rom = {OP_CSUP,  8'h00};
                7'd73:  rom = {OP_CMD,   8'hE0};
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
                7'd90:  rom = {OP_CMD,   8'hE1};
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
    // メイン FSM
    // ----------------------------------------------------------------
    localparam [3:0] ST_OP       = 4'd0;
    localparam [3:0] ST_SENDWAIT = 4'd2;
    localparam [3:0] ST_DELAY    = 4'd3;
    localparam [3:0] ST_CSUP     = 4'd4;
    localparam [3:0] ST_DSTEP    = 4'd5;
    localparam [3:0] ST_DSEND    = 4'd6;   // (未使用: 実績版の名残)
    localparam [3:0] ST_DWAIT    = 4'd7;
    localparam [3:0] ST_DCSUP    = 4'd8;
    localparam [3:0] ST_DPREP    = 4'd10;  // RAM 読み出し待ち (ピクセル境界)

    reg [3:0]  state;
    reg [6:0]  pc;
    reg [31:0] wait_cnt;
    reg [7:0]  ms_cnt;
    reg [31:0] prescale;

    wire [9:0] cur_op   = rom(pc);
    wire [1:0] cur_kind = cur_op[9:8];
    wire [7:0] cur_arg  = cur_op[7:0];
    wire       last_op  = (pc == ROM_LEN - 1);

    // 描画フェーズ
    reg [4:0]  dstep;
    reg [8:0]  px_x;      // 0..319
    reg [7:0]  px_y;      // 0..239
    assign pix_x = px_x;
    assign pix_y = px_y;
    wire       last_pixel = (px_x == 9'd319) && (px_y == 8'd239);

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
            5'd3:  d_byte = 8'h01;
            5'd4:  d_byte = 8'h3F;                        // 列 0..319
            5'd5:  d_valid = 1'b0;                        // CS up
            5'd6:  begin d_dc = 1'b0; d_byte = 8'h2B; end  // RASET
            5'd7:  d_byte = 8'h00;
            5'd8:  d_byte = 8'h00;
            5'd9:  d_byte = 8'h00;
            5'd10: d_byte = 8'hEF;                        // 行 0..239
            5'd11: d_valid = 1'b0;                        // CS up
            5'd12: begin d_dc = 1'b0; d_byte = 8'h2C; end  // RAMWR
            5'd13: d_byte = pix_color[15:8];
            5'd14: d_byte = pix_color[7:0];
            5'd15: d_valid = 1'b0;                        // CS up → 次フレーム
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
            px_x      <= 9'd0;
            px_y      <= 8'd0;
        end else begin
            eng_start <= 1'b0;
            case (state)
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
                            ms_cnt   <= cur_arg;
                            prescale <= CYCLES_PER_MS - 1;
                            state    <= ST_DELAY;
                        end
                        default: begin  // OP_CSUP
                            spi_cs_n <= 1'b1;
                            wait_cnt <= 32'd64;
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
                            // 1 ピクセル完了
                            if (last_pixel) begin
                                px_x  <= 9'd0;
                                px_y  <= 8'd0;
                                dstep <= 5'd15;
                                state <= ST_DSTEP;
                            end else begin
                                if (px_x == 9'd319) begin
                                    px_x <= 9'd0;
                                    px_y <= px_y + 8'd1;
                                end else begin
                                    px_x <= px_x + 9'd1;
                                end
                                dstep <= 5'd13;
                                state <= ST_DPREP;  // RAM 読みを 1 サイクル待つ
                            end
                        end else begin
                            dstep <= dstep + 5'd1;
                            state <= ST_DSTEP;
                        end
                    end
                end
                ST_DPREP: begin
                    state <= ST_DSTEP;
                end
                ST_DCSUP: begin
                    if (wait_cnt == 32'd0) begin
                        if (dstep == 5'd15) begin
                            dstep <= 5'd0;        // 連続リフレッシュ
                            state <= ST_DSTEP;
                        end else begin
                            dstep <= dstep + 5'd1;
                            state <= ST_DSTEP;
                        end
                    end else begin
                        wait_cnt <= wait_cnt - 32'd1;
                    end
                end
                default: state <= ST_OP;
            endcase
        end
    end

endmodule

`default_nettype wire
