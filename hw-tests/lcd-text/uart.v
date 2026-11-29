// uart.v — 115200 8N1 の単純 UART (lcd-text 用に ../../secd/uart.v を複写し DIV をパラメータ化)。
// ../lisp-sd/soc.v の UART 部（DIV=434、50MHz）を部品化したもの。
// 受信は保持レジスタ 1 バイトのみ（FIFO なし）：rx_valid が立って
// いる間に完了したバイトは捨てられる（soc.v と同じ意味論）。
// 送信は tx_send パルスで 1 バイト（送信中は無視）。

`default_nettype none

module uart #(
    parameter DIV = 434   // 50MHz / 115200 baud
) (
    input  wire       clk,
    input  wire       rst,
    input  wire       rx_pin,
    output wire       tx_pin,
    output reg  [7:0] rx_data,
    output reg        rx_valid,
    input  wire       rx_read,
    input  wire [7:0] tx_data,
    input  wire       tx_send,
    output reg        tx_busy
);

    // ---- TX ----
    reg [9:0] tx_frame;
    reg [3:0] tx_idx;
    reg [9:0] tx_cnt;

    assign tx_pin = tx_busy ? tx_frame[tx_idx] : 1'b1;

    // ---- RX ----
    reg       rx_s1, rx_s2;
    reg [1:0] rx_state;
    reg [9:0] rx_cnt;
    reg [3:0] rx_bits;
    reg [7:0] rx_shift;

    always @(posedge clk) begin
        if (rst) begin
            tx_busy <= 1'b0; tx_frame <= 10'h3FF; tx_idx <= 4'd0;
            tx_cnt <= 10'd0;
            rx_data <= 8'd0; rx_valid <= 1'b0;
            rx_s1 <= 1'b1; rx_s2 <= 1'b1; rx_state <= 2'd0;
            rx_cnt <= 10'd0; rx_bits <= 4'd0; rx_shift <= 8'd0;
        end else begin
            if (rx_read) rx_valid <= 1'b0;
            // TX FSM
            if (tx_send && !tx_busy) begin
                tx_frame <= {1'b1, tx_data, 1'b0};
                tx_idx <= 4'd0;
                tx_cnt <= DIV - 1;
                tx_busy <= 1'b1;
            end else if (tx_busy) begin
                if (tx_cnt == 0) begin
                    tx_cnt <= DIV - 1;
                    tx_idx <= tx_idx + 1'b1;
                    if (tx_idx == 9) tx_busy <= 1'b0;
                end else begin
                    tx_cnt <= tx_cnt - 1'b1;
                end
            end
            // RX FSM
            rx_s1 <= rx_pin;
            rx_s2 <= rx_s1;
            case (rx_state)
                0: if (!rx_s2) begin rx_state <= 1; rx_cnt <= DIV/2; end
                1: if (rx_cnt == 0) begin
                       if (!rx_s2) begin
                           rx_state <= 2; rx_cnt <= DIV - 1; rx_bits <= 0;
                       end else rx_state <= 0;
                   end else rx_cnt <= rx_cnt - 1'b1;
                2: if (rx_cnt == 0) begin
                       rx_shift <= {rx_s2, rx_shift[7:1]};
                       rx_cnt <= DIV - 1;
                       rx_bits <= rx_bits + 1'b1;
                       if (rx_bits == 7) rx_state <= 3;
                   end else rx_cnt <= rx_cnt - 1'b1;
                3: if (rx_cnt == 0) begin
                       rx_state <= 0;
                       if (!rx_valid) begin
                           rx_data <= rx_shift;
                           rx_valid <= 1'b1;
                       end
                   end else rx_cnt <= rx_cnt - 1'b1;
                default: rx_state <= 0;
            endcase
        end
    end

endmodule

`default_nettype wire
