// scan_top.v — SDRAM address-aliasing scanner.
//
// For each address bit b (0..24): write marker A5A5 to word 0, write
// (5A00|b) to word (1<<b), then read both words back and print
//   B<b> R0=<word0> RB=<word(1<<b)>
// If bit b is dropped/stuck somewhere in the address path, the two
// writes land in the same cell and R0 reads back (5A00|b) instead of
// A5A5. Prints the full table, waits ~2.7s, repeats.
//
// Uses the production sdram.cst (original pin map) and sdram_ctrl.v.
`default_nettype none

module scan_top(
    input  wire        clk,        // 50MHz, ball E2
    input  wire        uart_rx,    // ball B3
    output wire        uart_tx,    // ball C3
    output wire        sdram_clk,
    output wire        sdram_cs,
    output wire        sdram_ras_n,
    output wire        sdram_cas_n,
    output wire        sdram_we_n,
    output wire [1:0]  sdram_ba,
    output wire [12:0] sdram_a,
    output wire [1:0]  sdram_dqm,
    inout  wire [15:0] sdram_dq
);

    // ---------------- power-on reset ----------------
    reg [15:0] por;
    initial por = 16'd0;
    always @(posedge clk) if (por != 16'hFFFF) por <= por + 16'd1;
    wire rst_n = (por == 16'hFFFF);

    assign sdram_clk = ~clk;

    // ---------------- UART + printer ----------------
    wire [7:0] p_tx_data;
    wire       p_tx_send;
    wire       uart_tx_busy;

    uart u_uart(
        .clk(clk), .rst(~rst_n),
        .rx_pin(uart_rx), .tx_pin(uart_tx),
        .rx_data(), .rx_valid(),
        .rx_read(1'b0),
        .tx_data(p_tx_data), .tx_send(p_tx_send), .tx_busy(uart_tx_busy)
    );

    reg        print_req;
    reg  [3:0] print_id;
    reg  [31:0] pr_dec;
    reg  [15:0] pr_hex, pr_hex2;
    wire       print_busy;

    printer_scan u_printer(
        .clk(clk), .rst_n(rst_n),
        .print_req(print_req), .msg_id(print_id),
        .p_dec(pr_dec), .p_dec2(32'd0), .p_hex(pr_hex), .p_hex2(pr_hex2),
        .print_busy(print_busy),
        .tx_data(p_tx_data), .tx_send(p_tx_send), .tx_busy(uart_tx_busy)
    );

    // ---------------- SDRAM controller ----------------
    reg         cmd_valid, cmd_wr;
    reg  [24:0] cmd_addr;
    reg  [15:0] cmd_wdata;
    wire        cmd_accept, cmd_done, init_done;
    wire [15:0] ctl_rd_data;

    sdram_ctrl u_ctrl(
        .clk(clk), .rst_n(rst_n),
        .cmd_valid(cmd_valid), .cmd_wr(cmd_wr), .cmd_addr(cmd_addr),
        .cmd_wdata(cmd_wdata), .cmd_accept(cmd_accept),
        .cmd_done(cmd_done), .rd_data(ctl_rd_data), .init_done(init_done),
        .sdram_cs(sdram_cs), .sdram_ras_n(sdram_ras_n),
        .sdram_cas_n(sdram_cas_n), .sdram_we_n(sdram_we_n),
        .sdram_ba(sdram_ba), .sdram_a(sdram_a),
        .sdram_dqm(sdram_dqm), .sdram_dq(sdram_dq)
    );

    // ---------------- scan FSM ----------------
    localparam [3:0] S_WAIT_INIT = 4'd0,
                     S_PRT_REQ   = 4'd1,
                     S_PRT_ACK   = 4'd2,
                     S_PRT_WAIT  = 4'd3,
                     S_ISSUE     = 4'd4,
                     S_ACCEPT    = 4'd5,
                     S_DONE      = 4'd6,
                     S_NEXT      = 4'd7,
                     S_HOLD      = 4'd8;

    reg [3:0]  state, ret_state;
    reg [4:0]  bit_idx;        // 0..24
    reg [1:0]  step;           // 0=WR0, 1=WRB, 2=RD0, 3=RDB
    reg [15:0] r0_val, rb_val;
    reg [31:0] hold_cnt;

    wire [24:0] probe_addr = (25'd1 << bit_idx);
    wire [15:0] probe_data = {8'h5A, 3'b000, bit_idx};

    always @(posedge clk) begin
        if (!rst_n) begin
            state     <= S_WAIT_INIT;
            ret_state <= S_WAIT_INIT;
            print_req <= 1'b0;
            print_id  <= 4'd0;
            pr_dec    <= 32'd0;
            pr_hex    <= 16'd0;
            pr_hex2   <= 16'd0;
            cmd_valid <= 1'b0;
            cmd_wr    <= 1'b0;
            cmd_addr  <= 25'd0;
            cmd_wdata <= 16'd0;
            bit_idx   <= 5'd0;
            step      <= 2'd0;
            r0_val    <= 16'd0;
            rb_val    <= 16'd0;
            hold_cnt  <= 32'd0;
        end else begin
            case (state)
                S_WAIT_INIT: begin
                    if (init_done) begin
                        print_id  <= 4'd0;
                        print_req <= 1'b1;
                        ret_state <= S_NEXT;
                        state     <= S_PRT_REQ;
                    end
                end
                // generic print sequence: req -> ack(busy high) -> wait(busy low) -> ret_state
                S_PRT_REQ: begin
                    print_req <= 1'b0;
                    state     <= S_PRT_ACK;
                end
                S_PRT_ACK: begin
                    if (print_busy) state <= S_PRT_WAIT;
                end
                S_PRT_WAIT: begin
                    if (!print_busy) state <= ret_state;
                end
                S_ISSUE: begin
                    case (step)
                        2'd0: begin cmd_wr <= 1'b1; cmd_addr <= 25'd0;     cmd_wdata <= 16'hA5A5;   end
                        2'd1: begin cmd_wr <= 1'b1; cmd_addr <= probe_addr; cmd_wdata <= probe_data; end
                        2'd2: begin cmd_wr <= 1'b0; cmd_addr <= 25'd0;     cmd_wdata <= 16'd0;       end
                        2'd3: begin cmd_wr <= 1'b0; cmd_addr <= probe_addr; cmd_wdata <= 16'd0;      end
                    endcase
                    cmd_valid <= 1'b1;
                    state     <= S_ACCEPT;
                end
                S_ACCEPT: begin
                    if (cmd_accept) begin
                        cmd_valid <= 1'b0;
                        state     <= S_DONE;
                    end
                end
                S_DONE: begin
                    if (cmd_done) begin
                        if (step == 2'd2) r0_val <= ctl_rd_data;
                        if (step == 2'd3) rb_val <= ctl_rd_data;
                        if (step == 2'd3) begin
                            pr_dec    <= {27'd0, bit_idx};
                            pr_hex    <= (step == 2'd3) ? r0_val : r0_val;
                            pr_hex2   <= ctl_rd_data;
                            print_id  <= 4'd1;
                            print_req <= 1'b1;
                            ret_state <= S_NEXT;
                            state     <= S_PRT_REQ;
                        end else begin
                            step  <= step + 2'd1;
                            state <= S_ISSUE;
                        end
                    end
                end
                S_NEXT: begin
                    if (print_id == 4'd0) begin
                        // "SCAN START" just printed; begin bit 0
                        bit_idx <= 5'd0;
                        step    <= 2'd0;
                        state   <= S_ISSUE;
                    end else if (bit_idx == 5'd24) begin
                        print_id  <= 4'd2;
                        print_req <= 1'b1;
                        ret_state <= S_HOLD;
                        state     <= S_PRT_REQ;
                    end else begin
                        bit_idx <= bit_idx + 5'd1;
                        step    <= 2'd0;
                        state   <= S_ISSUE;
                    end
                end
                S_HOLD: begin
                    if (print_id == 4'd2) begin
                        // "SCAN DONE" printed via ret_state path lands here
                        print_id <= 4'd0;
                        hold_cnt <= 32'd0;
                    end
                    if (hold_cnt >= 32'd134000000) begin
                        print_id  <= 4'd0;
                        print_req <= 1'b1;
                        ret_state <= S_NEXT;
                        state     <= S_PRT_REQ;
                    end else begin
                        hold_cnt <= hold_cnt + 32'd1;
                        state    <= S_HOLD;
                    end
                end
                default: state <= S_WAIT_INIT;
            endcase
        end
    end
endmodule

`default_nettype wire
