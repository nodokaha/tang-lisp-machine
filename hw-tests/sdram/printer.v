// printer.v — tiny UART message printer for the SDRAM test.
//
// Sends one of a fixed set of messages (msg_id) over the UART TX
// from secd/uart.v. Message text is a per-index byte table; four
// escape codes insert numeric parameters latched at print_req:
//   8'h01 -> p_dec  as unsigned decimal (no leading zeros)
//   8'h03 -> p_dec2 as unsigned decimal
//   8'h02 -> p_hex  as 4 hex digits
//   8'h04 -> p_hex2 as 4 hex digits
//   8'h00 -> end of message
// Decimal conversion is done by repeated subtraction of powers of
// ten (max 9 subtractions per digit), so the logic stays small and
// off the timing-critical path.

`default_nettype none

module printer(
    input  wire        clk,
    input  wire        rst_n,
    input  wire        print_req,
    input  wire [3:0]  msg_id,
    input  wire [31:0] p_dec,
    input  wire [31:0] p_dec2,
    input  wire [15:0] p_hex,
    input  wire [15:0] p_hex2,
    output reg         print_busy,
    // to uart.v TX
    output reg  [7:0]  tx_data,
    output reg         tx_send,
    input  wire        tx_busy
);

    // Message table: each message is a byte concatenation;
    // escape bytes 01/03 = decimal p_dec/p_dec2, 02/04 = hex p_hex/p_hex2.
    function [7:0] msg_char(input [3:0] id, input [5:0] idx);
        reg [383:0] s;
        reg [6:0] slen;
        begin
            s = 384'd0; slen = 7'd0;
            case (id)
            4'd0: begin s = {"SDRAM TEST START", 8'h0D, 8'h0A}; slen = 7'd18; end
            4'd1: begin s = {"INIT DONE", 8'h0D, 8'h0A}; slen = 7'd11; end
            4'd2: begin s = {"WR ", 8'h01, "MB", 8'h0D, 8'h0A}; slen = 7'd8; end
            4'd3: begin s = {"RD ", 8'h01, "MB", 8'h0D, 8'h0A}; slen = 7'd8; end
            4'd4: begin s = {"WALK AAAA/5555", 8'h0D, 8'h0A}; slen = 7'd16; end
            4'd5: begin s = {"BITS", 8'h0D, 8'h0A}; slen = 7'd6; end
            4'd6: begin s = {"SDRAM TEST PASS errors=0 bytes=", 8'h01, 8'h0D, 8'h0A}; slen = 7'd34; end
            4'd7: begin s = {"SDRAM TEST FAIL errors=", 8'h01, 8'h0D, 8'h0A}; slen = 7'd26; end
            4'd8: begin s = {"FIRST word=", 8'h01, " exp=", 8'h02, " got=", 8'h04, 8'h0D, 8'h0A}; slen = 7'd26; end
            default: begin s = 384'd0; slen = 7'd0; end
            endcase
            msg_char = (idx < slen) ? s[(slen - 7'd1 - {1'b0, idx}) * 8 +: 8] : 8'h00;
        end
    endfunction

    function [31:0] pow10(input [3:0] i);
        case (i)
            4'd0: pow10 = 32'd1000000000;
            4'd1: pow10 = 32'd100000000;
            4'd2: pow10 = 32'd10000000;
            4'd3: pow10 = 32'd1000000;
            4'd4: pow10 = 32'd100000;
            4'd5: pow10 = 32'd10000;
            4'd6: pow10 = 32'd1000;
            4'd7: pow10 = 32'd100;
            4'd8: pow10 = 32'd10;
            default: pow10 = 32'd1;
        endcase
    endfunction

    function [7:0] hexchar(input [3:0] n);
        hexchar = (n < 4'd10) ? (8'h30 + {4'b0, n}) : (8'h57 + {4'b0, n}); // 'a'=0x61 -> n-10+0x61 = n+0x57
    endfunction

    // ---------------- FSM ----------------
    localparam [2:0] P_IDLE = 3'd0,
                     P_FETCH = 3'd1,
                     P_SEND = 3'd2,
                     P_DEC = 3'd3,
                     P_DEC_SEND = 3'd4,
                     P_HEX = 3'd5;

    reg [2:0]  state;
    reg [2:0]  send_ret;     // where to go after P_SEND
    reg [3:0]  cur_id;
    reg [5:0]  idx;
    reg [31:0] r_dec, r_dec2;
    reg [15:0] r_hex, r_hex2;
    // decimal engine
    reg [31:0] dec_val;
    reg [3:0]  pow_idx;
    reg [3:0]  dec_cnt;
    reg        dec_started;
    // hex engine
    reg [15:0] hex_val;
    reg [1:0]  hex_idx;

    wire [7:0] cur_char = msg_char(cur_id, idx);

    always @(posedge clk) begin
        if (!rst_n) begin
            state       <= P_IDLE;
            print_busy  <= 1'b0;
            tx_send     <= 1'b0;
            tx_data     <= 8'd0;
            idx         <= 6'd0;
            cur_id      <= 4'd0;
            send_ret    <= P_FETCH;
            dec_val     <= 32'd0;
            pow_idx     <= 4'd0;
            dec_cnt     <= 4'd0;
            dec_started <= 1'b0;
            hex_val     <= 16'd0;
            hex_idx     <= 2'd0;
            r_dec <= 32'd0; r_dec2 <= 32'd0; r_hex <= 16'd0; r_hex2 <= 16'd0;
        end else begin
            tx_send <= 1'b0;
            case (state)
            P_IDLE: begin
                print_busy <= 1'b0;
                if (print_req) begin
                    cur_id     <= msg_id;
                    r_dec      <= p_dec;
                    r_dec2     <= p_dec2;
                    r_hex      <= p_hex;
                    r_hex2     <= p_hex2;
                    idx        <= 6'd0;
                    print_busy <= 1'b1;
                    state      <= P_FETCH;
                end
            end
            P_FETCH: begin
                if (cur_char == 8'h00) begin
                    print_busy <= 1'b0;
                    state      <= P_IDLE;
                end else if (cur_char == 8'h01 || cur_char == 8'h03) begin
                    dec_val     <= (cur_char == 8'h01) ? r_dec : r_dec2;
                    pow_idx     <= 4'd0;
                    dec_cnt     <= 4'd0;
                    dec_started <= 1'b0;
                    state       <= P_DEC;
                end else if (cur_char == 8'h02 || cur_char == 8'h04) begin
                    hex_val <= (cur_char == 8'h02) ? r_hex : r_hex2;
                    hex_idx <= 2'd0;
                    state   <= P_HEX;
                end else begin
                    tx_data  <= cur_char;
                    send_ret <= P_FETCH;
                    idx      <= idx + 6'd1;
                    state    <= P_SEND;
                end
            end
            P_SEND: begin
                if (!tx_busy) begin
                    tx_send <= 1'b1;
                    state   <= send_ret;
                end
            end
            P_DEC: begin
                if (dec_val >= pow10(pow_idx)) begin
                    dec_val <= dec_val - pow10(pow_idx);
                    dec_cnt <= dec_cnt + 4'd1;
                end else begin
                    // digit complete
                    if (dec_cnt != 4'd0 || dec_started || pow_idx == 4'd9) begin
                        tx_data  <= 8'h30 + {4'b0, dec_cnt};
                        send_ret <= P_DEC_SEND;
                        state    <= P_SEND;
                    end else begin
                        // skip leading zero
                        pow_idx <= pow_idx + 4'd1;
                        dec_cnt <= 4'd0;
                    end
                end
            end
            P_DEC_SEND: begin
                // digit was sent; move to next digit or back to text
                dec_started <= 1'b1;
                dec_cnt     <= 4'd0;
                if (pow_idx == 4'd9) begin
                    idx   <= idx + 6'd1;
                    state <= P_FETCH;
                end else begin
                    pow_idx <= pow_idx + 4'd1;
                    state   <= P_DEC;
                end
            end
            P_HEX: begin
                tx_data  <= hexchar(hex_val[15:12]);
                send_ret <= P_HEX;
                if (!tx_busy) begin
                    // P_SEND pattern inlined via send_ret trick:
                    // go to P_SEND, it returns here; use hex_idx==3
                    // plus a flag in send_ret handling below.
                    state <= P_SEND;
                end
            end
            default: state <= P_IDLE;
            endcase
            // hex sequencing handled in P_SEND return path:
            if (state == P_SEND && send_ret == P_HEX && !tx_busy) begin
                // (tx_send was pulsed above)
                if (hex_idx == 2'd3) begin
                    idx     <= idx + 6'd1;
                    state   <= P_FETCH;
                end else begin
                    hex_idx <= hex_idx + 2'd1;
                    hex_val <= {hex_val[11:0], 4'b0};
                    state   <= P_HEX;
                end
            end
        end
    end

endmodule

`default_nettype wire
