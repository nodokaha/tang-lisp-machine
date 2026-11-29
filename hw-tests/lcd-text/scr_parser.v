// scr_parser.v -- SCREEN-PROTOCOL v1 (../../SCREEN-PROTOCOL.md) の受信機
//
// UART バイト列から
//   "#SCR# 40 15\n" (16進30行: 文字行/属性行 × 15行) "#END#\n"
// のフレームを切り出し、グリッド RAM へ書き込む。
// - 16進は小文字が正だが大文字も受理する。CR は無視する。
// - 形式が崩れたらフレームを破棄し、次の "#SCR#" で再同期する。
// - 書き込みは受信バイト処理と同サイクルの 1 サイクルパルス。
`default_nettype none

module scr_parser(
    input  wire       clk,
    input  wire       rst,
    input  wire [7:0] rx_data,
    input  wire       rx_valid,
    output wire       rx_read,
    output reg        wr_en,      // 1 サイクルパルス
    output reg  [9:0] wr_addr,    // 行*40+列 (0..599)
    output reg  [7:0] wr_data,
    output reg        wr_attr,    // 0=文字 RAM, 1=属性 RAM
    output reg        frame_done  // 1 サイクルパルス
);
    assign rx_read = rx_valid;    // バイトは即時消費する

    localparam [2:0] P_HDR   = 3'd0;   // "#SCR# 40 15" を照合中
    localparam [2:0] P_HDRLF = 3'd1;   // ヘッダ直後の改行待ち
    localparam [2:0] P_HEX   = 3'd2;   // 16進行を受信中
    localparam [2:0] P_END   = 3'd3;   // "#END#" を照合中
    localparam [2:0] P_ENDLF = 3'd4;   // 末尾の改行待ち

    reg [2:0] state;
    reg [3:0] mpos;        // ヘッダ/フッタ照合位置
    reg [4:0] line_idx;    // 0..29 (偶数=文字行, 奇数=属性行)
    reg [5:0] byte_cnt;    // 行内のバイト数 0..40
    reg       nib_phase;   // 0=上位ニブル待ち, 1=下位ニブル待ち
    reg [3:0] nib_hi;

    function [7:0] hdr_char(input [3:0] i);
        case (i)
            4'd0:    hdr_char = "#";
            4'd1:    hdr_char = "S";
            4'd2:    hdr_char = "C";
            4'd3:    hdr_char = "R";
            4'd4:    hdr_char = "#";
            4'd5:    hdr_char = " ";
            4'd6:    hdr_char = "4";
            4'd7:    hdr_char = "0";
            4'd8:    hdr_char = " ";
            4'd9:    hdr_char = "1";
            4'd10:   hdr_char = "5";
            default: hdr_char = 8'h00;
        endcase
    endfunction

    function [7:0] end_char(input [3:0] i);
        case (i)
            4'd0:    end_char = "#";
            4'd1:    end_char = "E";
            4'd2:    end_char = "N";
            4'd3:    end_char = "D";
            4'd4:    end_char = "#";
            default: end_char = 8'h00;
        endcase
    endfunction

    function is_hex(input [7:0] c);
        is_hex = ((c >= "0") && (c <= "9")) ||
                 ((c >= "a") && (c <= "f")) ||
                 ((c >= "A") && (c <= "F"));
    endfunction

    function [3:0] hex_val(input [7:0] c);
        hex_val = (c <= "9") ? (c[3:0] - 4'd0) :
                  (c <= "F") ? (c[3:0] + 4'd9) : (c[3:0] + 4'd9);
    endfunction

    // 行番号 (line_idx/2 = 0..14) * 40 + 列
    wire [9:0] cell_addr = ({6'd0, line_idx[4:1]} << 5) +
                           ({6'd0, line_idx[4:1]} << 3) +
                           {4'd0, byte_cnt};

    always @(posedge clk) begin
        wr_en      <= 1'b0;
        frame_done <= 1'b0;
        if (rst) begin
            state     <= P_HDR;
            mpos      <= 4'd0;
            line_idx  <= 5'd0;
            byte_cnt  <= 6'd0;
            nib_phase <= 1'b0;
            nib_hi    <= 4'd0;
        end else if (rx_valid) begin
            case (state)
                P_HDR: begin
                    if (rx_data == hdr_char(mpos)) begin
                        if (mpos == 4'd10) begin
                            state <= P_HDRLF;
                            mpos  <= 4'd0;
                        end else begin
                            mpos <= mpos + 4'd1;
                        end
                    end else begin
                        mpos <= (rx_data == "#") ? 4'd1 : 4'd0;
                    end
                end
                P_HDRLF: begin
                    if (rx_data == "\n") begin
                        state     <= P_HEX;
                        line_idx  <= 5'd0;
                        byte_cnt  <= 6'd0;
                        nib_phase <= 1'b0;
                    end else if (rx_data != "\r") begin
                        state <= P_HDR;
                        mpos  <= (rx_data == "#") ? 4'd1 : 4'd0;
                    end
                end
                P_HEX: begin
                    if (is_hex(rx_data)) begin
                        if (!nib_phase) begin
                            nib_hi    <= hex_val(rx_data);
                            nib_phase <= 1'b1;
                        end else begin
                            wr_en     <= 1'b1;
                            wr_addr   <= cell_addr;
                            wr_data   <= {nib_hi, hex_val(rx_data)};
                            wr_attr   <= line_idx[0];
                            nib_phase <= 1'b0;
                            byte_cnt  <= byte_cnt + 6'd1;
                        end
                    end else if (rx_data == "\n") begin
                        nib_phase <= 1'b0;
                        if (byte_cnt == 6'd40) begin
                            byte_cnt <= 6'd0;
                            if (line_idx == 5'd29) begin
                                state <= P_END;
                                mpos  <= 4'd0;
                            end else begin
                                line_idx <= line_idx + 5'd1;
                            end
                        end else begin
                            state <= P_HDR;   // 行長が違う: 破棄して再同期
                            mpos  <= 4'd0;
                        end
                    end else if (rx_data != "\r") begin
                        state <= P_HDR;       // 16進でない文字: 破棄
                        mpos  <= (rx_data == "#") ? 4'd1 : 4'd0;
                    end
                end
                P_END: begin
                    if (rx_data == end_char(mpos)) begin
                        if (mpos == 4'd4) begin
                            state <= P_ENDLF;
                            mpos  <= 4'd0;
                        end else begin
                            mpos <= mpos + 4'd1;
                        end
                    end else begin
                        state <= P_HDR;
                        mpos  <= (rx_data == "#") ? 4'd1 : 4'd0;
                    end
                end
                P_ENDLF: begin
                    if (rx_data == "\n") begin
                        frame_done <= 1'b1;
                        state      <= P_HDR;
                    end else if (rx_data != "\r") begin
                        state <= P_HDR;
                        mpos  <= (rx_data == "#") ? 4'd1 : 4'd0;
                    end
                end
                default: state <= P_HDR;
            endcase
        end
    end

endmodule

`default_nettype wire
