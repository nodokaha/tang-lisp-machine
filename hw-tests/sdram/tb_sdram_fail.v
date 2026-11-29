// tb_sdram_fail.v — fault-injection testbench: the model flips
// every read of chip0 word 5, so the DUT must report exactly
// 6 errors (one per phase) with first word=5 exp=0005 got=fffa,
// exercising the FAIL verdict, decimal and hex printing.

`timescale 1ns/1ps
`default_nettype none

module tb_sdram_fail;
    reg clk = 1'b0;
    always #10 clk = ~clk;   // 50MHz

    wire        uart_tx;
    wire [31:0] model_errors, model_refs;

    sim_top #(.INJECT(1)) top(.clk(clk), .uart_tx(uart_tx),
                .model_errors(model_errors), .model_refs(model_refs));

    reg [319:0] tail;        // last 40 bytes
    reg         found_fail, found_first;
    integer     nbytes;
    initial begin
        tail = 320'd0;
        found_fail = 1'b0;
        found_first = 1'b0;
        nbytes = 0;
    end

    task recv_byte(output [7:0] b);
        integer i;
        begin
            @(negedge uart_tx);
            repeat (217) @(posedge clk);
            if (uart_tx !== 1'b0) begin
                b = 8'hFF;
            end else begin
                for (i = 0; i < 8; i = i + 1) begin
                    repeat (434) @(posedge clk);
                    b[i] = uart_tx;
                end
                repeat (434) @(posedge clk);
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
            tail = {tail[311:0], ch};
            if (tail[191:0] == "SDRAM TEST FAIL errors=6") found_fail = 1'b1;
            if (tail[239:0] == "FIRST word=5 exp=0005 got=fffa") found_first = 1'b1;
        end
    end

    initial begin
        wait (found_fail && found_first);
        repeat (2000) @(posedge clk);
        $display("");
        if (model_errors == 0) begin
            $display("SIM RESULT: PASS (fault injection detected as expected)");
        end else begin
            $display("SIM RESULT: FAIL (model_errors=%0d)", model_errors);
        end
        $finish;
    end

    initial begin
        repeat (40000000) @(posedge clk);
        $display("");
        $display("SIM RESULT: FAIL (timeout: fail=%0d first=%0d)",
                 found_fail, found_first);
        $finish;
    end
endmodule

`default_nettype wire
