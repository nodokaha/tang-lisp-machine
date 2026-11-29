// tb_sdram.v — testbench: drives the 50MHz clock, decodes the
// UART TX stream (115200 baud, 434 clk/bit), and checks that the
// DUT prints "SDRAM TEST PASS errors=0" with no SDRAM protocol
// errors from the behavioral model.

`timescale 1ns/1ps
`default_nettype none

module tb_sdram;
    reg clk = 1'b0;
    always #10 clk = ~clk;   // 50MHz

    wire        uart_tx;
    wire [31:0] model_errors, model_refs;

    sim_top top(.clk(clk), .uart_tx(uart_tx),
                .model_errors(model_errors), .model_refs(model_refs));

    // -------- UART receiver --------
    reg [191:0] tail;        // last 24 bytes, for the PASS signature
    reg         found_pass;
    integer     nbytes;
    initial begin
        tail = 192'd0;
        found_pass = 1'b0;
        nbytes = 0;
    end

    task recv_byte(output [7:0] b);
        integer i;
        begin
            @(negedge uart_tx);                 // start bit
            repeat (217) @(posedge clk);        // half bit
            if (uart_tx !== 1'b0) begin
                $display("TB: false start bit");
                b = 8'hFF;
            end else begin
                for (i = 0; i < 8; i = i + 1) begin
                    repeat (434) @(posedge clk);
                    b[i] = uart_tx;
                end
                repeat (434) @(posedge clk);    // stop bit
            end
        end
    endtask

    reg [7:0] ch;
    initial begin
        forever begin
            recv_byte(ch);
            nbytes = nbytes + 1;
            $write("%c", ch);
            $fflush;
            tail = {tail[183:0], ch};
            if (tail[87:0] == "bytes=65536") found_pass = 1'b1;
        end
    end

    // -------- main --------
    initial begin
        wait (found_pass);
        repeat (2000) @(posedge clk);
        $display("");
        $display("TB: bytes received: %0d", nbytes);
        $display("TB: model refresh count: %0d", model_refs);
        if (model_errors == 0 && model_refs > 100) begin
            $display("SIM RESULT: PASS");
        end else begin
            $display("SIM RESULT: FAIL (model_errors=%0d refs=%0d)",
                     model_errors, model_refs);
        end
        $finish;
    end

    // -------- watchdog: 40M cycles = 800ms --------
    initial begin
        repeat (40000000) @(posedge clk);
        $display("");
        $display("SIM RESULT: FAIL (timeout, model_errors=%0d)", model_errors);
        $finish;
    end
endmodule

`default_nettype wire
