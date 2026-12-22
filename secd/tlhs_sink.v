// tlhs_sink.v — TLHS イメージのバイト列を受ける側（M2 で新設）。
// M1 の secd_top 内ローダの「ヘッダ解釈＋ペイロード組立＋
// チェックサム」を部品化したもの。意味論は M1 と同一。
//
// 使い方：start パルスで開始し、以後ヘッダのオフセット 4 から
// のバイト列を byte_valid パルスで流す（マジック 4 バイトの
// 照合は送り手の責任）。ヘッダ末尾で used が 0 または
// HCELLS（262144）超なら hdr_bad、ペイロード完了時に
// チェックサムが合えば img_ok、合わなければ img_bad を
// 1 サイクル出す。（上限は M1 時代の 8192 から C3c-2 で拡張：
//  12232 セルのチェーンイメージが hdr_bad で黙って落ちたため）
// セルは完成するたび load_we で 1 サイクルずつ書き出す。
// hdr_* はヘッダ解釈後に有効で、img_ok の時点で安定している。

`default_nettype none

module tlhs_sink(
    input  wire        clk,
    input  wire        rst,
    input  wire        start,
    input  wire        byte_valid,
    input  wire [7:0]  byte_data,
    output reg         load_we,
    output reg  [17:0] load_idx,
    output reg  [31:0] load_car,
    output reg  [31:0] load_cdr,
    output reg  [31:0] hdr_used,
    output reg  [31:0] hdr_S,
    output reg  [31:0] hdr_E,
    output reg  [31:0] hdr_C,
    output reg  [31:0] hdr_D,
    output reg         img_ok,
    output reg         img_bad,
    output reg         hdr_bad
);
    localparam S_IDLE = 2'd0, S_HDR = 2'd1, S_PAY = 2'd2, S_PAYW = 2'd3;

    reg [1:0]  state;
    reg [9:0]  hcount;            // ヘッダ内バイト位置（4..511）
    reg [31:0] cur;               // フィールド組み立て用
    reg [31:0] hdr_cksum;
    reg [20:0] pcount;            // ペイロード内バイト位置
    reg [31:0] car_acc, cksum_acc;
    reg [31:0] w_car, w_cdr;

    wire [21:0] pay_last = ({4'd0, hdr_used[17:0]} << 3) - 22'd1;
    wire last_pay = (pcount == pay_last[20:0]);

    always @(posedge clk) begin
        if (rst) begin
            state <= S_IDLE; hcount <= 10'd0; pcount <= 21'd0;
            cur <= 32'd0; hdr_used <= 32'd0; hdr_S <= 32'd0;
            hdr_E <= 32'd0; hdr_C <= 32'd0; hdr_D <= 32'd0;
            hdr_cksum <= 32'd0; car_acc <= 32'd0; cksum_acc <= 32'd0;
            w_car <= 32'd0; w_cdr <= 32'd0;
            load_we <= 1'b0; load_idx <= 18'd0;
            load_car <= 32'd0; load_cdr <= 32'd0;
            img_ok <= 1'b0; img_bad <= 1'b0; hdr_bad <= 1'b0;
        end else begin
            load_we <= 1'b0;
            img_ok <= 1'b0; img_bad <= 1'b0; hdr_bad <= 1'b0;
            if (start) begin
                state <= S_HDR; hcount <= 10'd4; cur <= 32'd0;
                pcount <= 21'd0; cksum_acc <= 32'd0; car_acc <= 32'd0;
            end else begin
                case (state)
                S_IDLE: begin end
                S_HDR: begin
                    if (byte_valid) begin
                        if (hcount[1:0] == 2'd3) begin
                            // u32 フィールドの確定（オフセット 8..31）
                            case (hcount[9:2])
                                8'd2: hdr_used <= {byte_data, cur[23:0]};
                                8'd3: hdr_S <= {byte_data, cur[23:0]};
                                8'd4: hdr_E <= {byte_data, cur[23:0]};
                                8'd5: hdr_C <= {byte_data, cur[23:0]};
                                8'd6: hdr_D <= {byte_data, cur[23:0]};
                                8'd7: hdr_cksum <= {byte_data, cur[23:0]};
                                default: begin end
                            endcase
                            cur <= 32'd0;
                        end else begin
                            cur <= cur | ({24'd0, byte_data} << (hcount[1:0] * 8));
                        end
                        if (hcount == 10'd511) begin
                            pcount <= 21'd0; cksum_acc <= 32'd0;
                            car_acc <= 32'd0;
                            if (hdr_used != 32'd0 && hdr_used <= 32'd262144)
                                state <= S_PAY;
                            else begin
                                hdr_bad <= 1'b1;
                                state <= S_IDLE;
                            end
                        end else begin
                            hcount <= hcount + 10'd1;
                        end
                    end
                end
                S_PAY: begin
                    if (byte_valid) begin
                        cksum_acc <= cksum_acc + {24'd0, byte_data};
                        case (pcount[2:0])
                            3'd0: car_acc[7:0] <= byte_data;
                            3'd1: car_acc[15:8] <= byte_data;
                            3'd2: car_acc[23:16] <= byte_data;
                            3'd3: car_acc[31:24] <= byte_data;
                            3'd4: begin w_car <= car_acc; w_cdr[7:0] <= byte_data; end
                            3'd5: w_cdr[15:8] <= byte_data;
                            3'd6: w_cdr[23:16] <= byte_data;
                            3'd7: begin
                                w_cdr[31:24] <= byte_data;
                                state <= S_PAYW;
                            end
                            default: begin end
                        endcase
                        if (pcount[2:0] != 3'd7)
                            pcount <= pcount + 21'd1;
                    end
                end
                S_PAYW: begin
                    load_we <= 1'b1;
                    load_idx <= pcount[20:3];
                    load_car <= w_car;
                    load_cdr <= w_cdr;
                    if (last_pay) begin
                        if (cksum_acc == hdr_cksum) img_ok <= 1'b1;
                        else img_bad <= 1'b1;
                        state <= S_IDLE;
                    end else begin
                        pcount <= pcount + 21'd1;
                        state <= S_PAY;
                    end
                end
                default: state <= S_IDLE;
                endcase
            end
        end
    end

endmodule

`default_nettype wire
