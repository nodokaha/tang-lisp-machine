// lcd_text_top.v -- PMOD-TFTLCD (ILI9341) 文字グリッド表示トップ
//
// UART (115200 8N1) で SCREEN-PROTOCOL v1 のフレームを受け取り、
// 40x15 文字グリッドを横長 320x240 で ILI9341 に描く。
// 起動直後はスプラッシュ (テストグリッド) を表示する。
//
// ピン配置 (2026-11-29 実機確定, ../lcd と同じ):
//   LCD は Dock 中段 J5: CS=A10, MOSI=E10, SCLK=K5, DC=K11
//   UART: tx=C3, rx=B3 / clk=E2 (50MHz)
// リセットは純 POR のみ (ボタン H11 は浮いて誤動作する実績があるため)。
`default_nettype none

module top #(
    parameter integer CYCLES_PER_MS = 50000,  // 50 MHz 前提
    parameter integer UART_DIV      = 434     // 50MHz / 115200
) (
    input  wire clk,       // E2 50MHz
    input  wire uart_rx,   // B3
    output wire uart_tx,   // C3
    output wire cs,        // A10
    output wire mosi,      // E10
    output wire dc,        // K11
    output wire sclk       // K5
);

    // ---- パレット (RGB565) ----
    localparam [15:0] FG = 16'hFF9B;   // warm off-white #FFF2D9
    localparam [15:0] BG = 16'h10C5;   // deep navy      #10182E

    // ---- POR (../lcd/lcd_top.v と同じ方式) ----
    localparam integer POR_MS = 10;
    reg [31:0] por_cnt  = 32'd0;
    reg        por_done = 1'b0;
    always @(posedge clk) begin
        if (!por_done) begin
            if (por_cnt >= POR_MS * CYCLES_PER_MS - 1) begin
                por_done <= 1'b1;
            end else begin
                por_cnt <= por_cnt + 32'd1;
            end
        end
    end
    wire rst = ~por_done;

    // ---- UART ----
    wire [7:0] rx_data;
    wire       rx_valid;
    wire       rx_read;
    uart #(.DIV(UART_DIV)) u_uart (
        .clk     (clk),
        .rst     (rst),
        .rx_pin  (uart_rx),
        .tx_pin  (uart_tx),
        .rx_data (rx_data),
        .rx_valid(rx_valid),
        .rx_read (rx_read),
        .tx_data (8'd0),
        .tx_send (1'b0),
        .tx_busy ()
    );

    // ---- プロトコルパーサ ----
    wire       p_wr_en;
    wire [9:0] p_wr_addr;
    wire [7:0] p_wr_data;
    wire       p_wr_attr;
    wire       frame_done;
    scr_parser u_parser (
        .clk       (clk),
        .rst       (rst),
        .rx_data   (rx_data),
        .rx_valid  (rx_valid),
        .rx_read   (rx_read),
        .wr_en     (p_wr_en),
        .wr_addr   (p_wr_addr),
        .wr_data   (p_wr_data),
        .wr_attr   (p_wr_attr),
        .frame_done(frame_done)
    );

    // ---- スプラッシュローダ (リセット後 600 セルを書く) ----
    reg        loading;
    reg  [9:0] load_idx;
    wire [8:0] splash_cell;
    splash_rom u_splash (
        .idx      (load_idx),
        .cell_data(splash_cell)
    );
    always @(posedge clk) begin
        if (rst) begin
            loading  <= 1'b1;
            load_idx <= 10'd0;
        end else if (loading) begin
            if (load_idx == 10'd599) begin
                loading <= 1'b0;
            end else begin
                load_idx <= load_idx + 10'd1;
            end
        end
    end

    // ---- グリッド RAM (文字/属性, 600 セル, 同期読み) ----
    reg [7:0] char_ram [0:599];
    reg [7:0] attr_ram [0:599];
    reg [7:0] char_q, attr_q;

    wire [9:0] wr_addr_mux  = loading ? load_idx : p_wr_addr;
    wire       wr_char_en   = loading | (p_wr_en & ~p_wr_attr);
    wire       wr_attr_en   = loading | (p_wr_en &  p_wr_attr);
    wire [7:0] wr_char_data = loading ? splash_cell[7:0] : p_wr_data;
    wire [7:0] wr_attr_data = loading ? {7'd0, splash_cell[8]} : p_wr_data;

    // ---- ピクセル → セル変換と色決定 ----
    wire [8:0] pix_x;
    wire [7:0] pix_y;
    wire [5:0] cell_col = pix_x[8:3];          // 0..39
    wire [3:0] cell_row = pix_y[7:4];          // 0..14
    wire [9:0] rd_addr  = ({6'd0, cell_row} << 5) +
                          ({6'd0, cell_row} << 3) +
                          {4'd0, cell_col};
    wire [2:0] glyph_row = pix_y[3:1];         // 縦 2 倍ドット
    wire [7:0] char_c = ((char_q >= 8'd32) && (char_q <= 8'd126)) ?
                        char_q : 8'd32;
    wire [7:0] font_bits;
    font_rom u_font (
        .ch  (char_c[6:0]),
        .row (glyph_row),
        .bits(font_bits)
    );
    wire       on_pixel  = font_bits[pix_x[2:0]] ^ attr_q[0];
    wire [15:0] pix_color = on_pixel ? FG : BG;

    always @(posedge clk) begin
        if (wr_char_en) char_ram[wr_addr_mux] <= wr_char_data;
        if (wr_attr_en) attr_ram[wr_addr_mux] <= wr_attr_data;
        char_q <= char_ram[rd_addr];
        attr_q <= attr_ram[rd_addr];
    end

    // ---- パネルコントローラ ----
    ili9341_text #(
        .CYCLES_PER_MS(CYCLES_PER_MS)
    ) u_lcd (
        .clk      (clk),
        .rst_n    (por_done),
        .spi_cs_n (cs),
        .spi_clk  (sclk),
        .spi_mosi (mosi),
        .spi_dc   (dc),
        .pix_x    (pix_x),
        .pix_y    (pix_y),
        .pix_color(pix_color)
    );
endmodule

`default_nettype wire
