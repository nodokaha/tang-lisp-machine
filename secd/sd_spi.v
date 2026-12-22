// sd_spi.v -- C3c-2: CPU-facing SD SPI byte engine.
//
// A single-byte SPI master (mode 0, MSB first) in the same
// style as sd_boot's engine: slow clock (div 62, ~403 kHz)
// for card init, fast clock (div 6, ~4.2 MHz) for transfers.
// Chip select is NOT part of this module -- the CPU drives it
// as a level through the SDCS prim, so the Lisp driver owns
// the whole command framing (including the 80-clock init
// ritual with CS released, done by exchanging 0xFF bytes).
//
// start pulses for one cycle with tx set; done pulses for
// one cycle when the exchange completes, with rx valid.

module sd_spi(
    input  wire       clk,
    input  wire       rst,
    input  wire       start,
    input  wire [7:0] tx,
    input  wire       fast,
    output reg        done,
    output reg  [7:0] rx,
    output wire       sck,
    output wire       mosi,
    input  wire       miso
);
    reg        e_busy = 1'b0;
    reg        e_sck = 1'b0;
    reg  [7:0] e_tx = 8'hFF;
    reg  [7:0] e_rx = 8'd0;
    reg  [2:0] e_bits = 3'd0;
    reg  [6:0] e_phase = 7'd0;
    reg        miso_s1 = 1'b1, miso_s2 = 1'b1;

    wire [6:0] e_div = fast ? 7'd6 : 7'd62;
    assign sck = e_sck;
    assign mosi = e_tx[7];

    always @(posedge clk) begin
        if (rst) begin
            e_busy <= 1'b0; e_sck <= 1'b0; e_tx <= 8'hFF;
            e_rx <= 8'd0; e_bits <= 3'd0; e_phase <= 7'd0;
            miso_s1 <= 1'b1; miso_s2 <= 1'b1; done <= 1'b0;
            rx <= 8'd0;
        end else begin
            miso_s1 <= miso;
            miso_s2 <= miso_s1;
            done <= 1'b0;
            if (start && !e_busy) begin
                e_tx <= tx; e_bits <= 3'd0; e_phase <= 7'd0;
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
                            rx <= e_rx;
                            done <= 1'b1;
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
endmodule
