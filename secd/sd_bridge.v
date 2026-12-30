// sd_bridge.v — デバッグ用 SD ブリッジ（UART <-> SD SPI）。
// JTAG で SRAM に入れて使う。カードを抜かずにセクタ読み書き
// するための最小構成（SECD SoC とは別 bitstream）。
//
// プロトコル（UART 115200 8N1、ホスト側は phone/sd_bridge_host.py）:
//   'I'                  -> SD 初期化。'K' 成功 / 'E' 失敗
//   'R' lba[31:24..7:0]  -> CMD17。512 バイト + 'K' / 'E'
//   'W' lba[31:24..7:0] 512 バイト -> CMD24。'K' / 'E'
//   'P'                  -> 'p'（生存確認）
// lba はブロックアドレス（SDHC 前提、CMD17/24 の引数そのまま）。

`default_nettype none

module top(
    input clk, output uart_tx, input uart_rx, output led,
    output sd_sck, output sd_mosi, input sd_miso, output sd_cs
);
    reg [15:0] rst_cnt = 0;
    reg resetn = 0;
    always @(posedge clk) begin
        if (!resetn) begin
            rst_cnt <= rst_cnt + 1'b1;
            if (rst_cnt == 16'hFFFF) resetn <= 1;
        end
    end
    wire rst = ~resetn;

    wire [7:0] rx_data;
    wire       rx_valid;
    reg        rx_read;
    reg  [7:0] tx_data;
    reg        tx_send;
    wire       tx_busy;
    uart u_uart(
        .clk(clk), .rst(rst), .rx_pin(uart_rx), .tx_pin(uart_tx),
        .rx_data(rx_data), .rx_valid(rx_valid), .rx_read(rx_read),
        .tx_data(tx_data), .tx_send(tx_send), .tx_busy(tx_busy)
    );

    reg        sd_start;
    reg  [7:0] sd_tx;
    reg        sd_fast;
    wire       sd_done;
    wire [7:0] sd_rx;
    reg        cs_r;
    assign sd_cs = ~cs_r;
    sd_spi u_sd_spi(
        .clk(clk), .rst(rst), .start(sd_start), .tx(sd_tx),
        .fast(sd_fast), .done(sd_done), .rx(sd_rx),
        .sck(sd_sck), .mosi(sd_mosi), .miso(sd_miso)
    );

    reg [7:0] sbuf [0:511];
    reg [9:0] idx;
    reg [31:0] lba;
    reg [7:0] cmd;
    reg [15:0] tries;
    reg [7:0] resp;

    localparam S_IDLE=0, S_LBA=1, S_WDATA=2,
               S_INIT0=3, S_INIT8=4, S_INIT55=5, S_INIT41=6,
               S_RD_CMD=7, S_RD_WAIT=8, S_RD_DATA=9, S_RD_CRC=10,
               S_WR_CMD=11, S_WR_DATA=12, S_WR_RESP=13, S_WR_BUSY=14,
               S_TXBUF=15, S_REPLY=16, S_XCHG=17, S_CMDSEQ=18,
               S_INIT41A=19, S_TXK=20, S_GAP=21;
    reg [4:0] state;
    reg [4:0] after_xchg;
    reg gap;
    reg [4:0] cmd_after;
    reg [3:0] seq_i;
    reg [7:0] seq_cmd;
    reg [31:0] seq_arg;
    reg [7:0] seq_crc;

    assign led = (state != S_IDLE);

    // 1 バイト交換：sd_tx を送って sd_rx を resp に取り after_xchg へ
    task xchg;
        input [7:0] b;
        input [4:0] nxt;
        begin
            sd_tx <= b;
            sd_start <= 1;
            after_xchg <= nxt;
            state <= S_XCHG;
        end
    endtask

    // CMD 送出シーケンス（0xFF, 0x40|cmd, arg BE, crc）→ 応答待ちは呼出側
    task cmdseq;
        input [7:0] c;
        input [31:0] a;
        input [7:0] crc;
        input [4:0] nxt;
        begin
            seq_cmd <= c; seq_arg <= a; seq_crc <= crc;
            seq_i <= 0; gap <= 0; cs_r <= 1;
            cmd_after <= nxt;
            state <= S_CMDSEQ;
        end
    endtask
    task cmdseqg;
        input [7:0] c;
        input [31:0] a;
        input [7:0] crc;
        input [4:0] nxt;
        begin
            seq_cmd <= c; seq_arg <= a; seq_crc <= crc;
            seq_i <= 0; gap <= 1; cs_r <= 1;
            cmd_after <= nxt;
            state <= S_CMDSEQ;
        end
    endtask

    always @(posedge clk) begin
        rx_read <= 0;
        tx_send <= 0;
        sd_start <= 0;
        if (rst) begin
            state <= S_IDLE;
            cs_r <= 0;
            sd_fast <= 0;
        end else begin
            case (state)
            S_IDLE: begin
                if (rx_valid) begin
                    rx_read <= 1;
                    cmd <= rx_data;
                    idx <= 0;
                    if (rx_data == "P") begin
                        tx_data <= "p"; state <= S_REPLY;
                    end else if (rx_data == "I") begin
                        cs_r <= 0; sd_fast <= 1; tries <= 0;
                        state <= S_INIT0;
                    end else if (rx_data == "R" || rx_data == "W") begin
                        state <= S_LBA;
                    end
                end
            end
            S_LBA: begin
                if (rx_valid) begin
                    rx_read <= 1;
                    lba <= {lba[23:0], rx_data};
                    idx <= idx + 1'b1;
                    if (idx == 3) begin
                        idx <= 0;
                        if (cmd == "W") state <= S_WDATA;
                        else begin
                            cs_r <= 1; tries <= 0;
                            cmdseq(17, {lba[23:0], rx_data}, 8'hFF,
                                   S_RD_CMD);
                        end
                    end
                end
            end
            S_WDATA: begin
                if (rx_valid) begin
                    rx_read <= 1;
                    sbuf[idx] <= rx_data;
                    idx <= idx + 1'b1;
                    if (idx == 511) begin
                        idx <= 0;
                        cs_r <= 1; tries <= 0;
                        cmdseq(24, lba, 8'hFF, S_WR_CMD);
                    end
                end
            end
            // ---- 初期化 ----
            S_INIT0: begin
                // CS=H で 10 バイト分のクロック
                if (tries < 10) begin
                    tries <= tries + 1'b1;
                    xchg(8'hFF, S_INIT0);
                end else begin
                    cs_r <= 1; tries <= 0;
                    cmdseq(0, 0, 8'h95, S_INIT8);
                end
            end
            S_INIT8: begin
                if (resp == 8'h01) begin
                    cmdseq(8, 32'h000001AA, 8'h87, S_INIT55);
                    tries <= 0;
                end else if (tries < 100) begin
                    tries <= tries + 1'b1;
                    xchg(8'hFF, S_INIT8);
                end else begin
                    cs_r <= 0; tx_data <= "E"; state <= S_REPLY;
                end
            end
            S_INIT55: begin
                // CMD8 の R7 残り 4 バイトを捨てる（tries で数える）
                if (tries < 4) begin
                    tries <= tries + 1'b1;
                    xchg(8'hFF, S_INIT55);
                end else begin
                    tries <= 0;
                    cmdseq(55, 0, 8'hFF, S_INIT41A);
                end
            end
            S_INIT41: begin
                if (resp == 8'h00) begin
                    cs_r <= 0; sd_fast <= 1;
                    tx_data <= "K"; state <= S_REPLY;
                end else if (tries < 1000) begin
                    tries <= tries + 1'b1;
                    cmdseq(55, 0, 8'hFF, S_INIT41A);
                end else begin
                    cs_r <= 0; tx_data <= "E"; state <= S_REPLY;
                end
            end
            S_INIT41A: begin
                cmdseq(41, 32'h40000000, 8'hFF, S_INIT41);
            end
            // ---- 読み ----
            S_RD_CMD: begin
                if (resp == 8'h00) begin
                    tries <= 0; state <= S_RD_WAIT;
                end else if (tries < 100) begin
                    tries <= tries + 1'b1;
                    xchg(8'hFF, S_RD_CMD);
                end else begin
                    cs_r <= 0; tx_data <= "E"; state <= S_REPLY;
                end
            end
            S_RD_WAIT: begin
                if (resp == 8'hFE) begin
                    idx <= 0; tries <= 0; state <= S_RD_DATA;
                end else if (tries < 10000) begin
                    tries <= tries + 1'b1;
                    xchg(8'hFF, S_RD_WAIT);
                end else begin
                    cs_r <= 0; tx_data <= "E"; state <= S_REPLY;
                end
            end
            S_RD_DATA: begin
                if (idx == 0 && tries == 0) begin
                    tries <= 1;
                    xchg(8'hFF, S_RD_DATA);
                end else begin
                    sbuf[idx] <= resp;
                    idx <= idx + 1'b1;
                    if (idx == 511) begin
                        tries <= 0; state <= S_RD_CRC;
                    end else begin
                        xchg(8'hFF, S_RD_DATA);
                    end
                end
            end
            S_RD_CRC: begin
                if (tries < 2) begin
                    tries <= tries + 1'b1;
                    xchg(8'hFF, S_RD_CRC);
                end else begin
                    cs_r <= 0; idx <= 0; state <= S_TXBUF;
                end
            end
            S_TXBUF: begin
                if (!tx_busy && !tx_send) begin
                    tx_data <= sbuf[idx];
                    tx_send <= 1;
                    idx <= idx + 1'b1;
                    if (idx == 511) begin
                        tx_data <= "K"; state <= S_REPLY;
                    end
                end
            end
            // ---- 書き ----
            S_WR_CMD: begin
                if (resp == 8'h00) begin
                    tries <= 0;
                    idx <= 0;
                    xchg(8'hFE, S_WR_DATA);
                end else if (tries < 100) begin
                    tries <= tries + 1'b1;
                    xchg(8'hFF, S_WR_CMD);
                end else begin
                    cs_r <= 0; tx_data <= "E"; state <= S_REPLY;
                end
            end
            S_WR_DATA: begin
                if (idx < 512) begin
                    xchg(sbuf[idx], S_WR_DATA);
                    idx <= idx + 1'b1;
                end else begin
                    tries <= 0;
                    xchg(8'hFF, S_WR_RESP);
                end
            end
            S_WR_RESP: begin
                if (tries == 0) begin
                    tries <= 1;
                    xchg(8'hFF, S_WR_RESP);
                end else if ((resp & 8'h1F) == 8'h05) begin
                    tries <= 0; state <= S_WR_BUSY;
                end else begin
                    cs_r <= 0; tx_data <= "E"; state <= S_REPLY;
                end
            end
            S_WR_BUSY: begin
                if (resp == 8'hFF) begin
                    cs_r <= 0; tx_data <= "K"; state <= S_REPLY;
                end else if (tries < 60000) begin
                    tries <= tries + 1'b1;
                    xchg(8'hFF, S_WR_BUSY);
                end else begin
                    cs_r <= 0; tx_data <= "E"; state <= S_REPLY;
                end
            end
            S_TXK: begin
                if (!tx_busy && !tx_send) begin
                    tx_data <= "K"; state <= S_REPLY;
                end
            end
            // ---- 共通 ----
            S_GAP: state <= cmd_after;
            S_GAP: state <= cmd_after;
            S_REPLY: begin
                if (!tx_busy && !tx_send) begin
                    tx_send <= 1;
                    state <= S_IDLE;
                end
            end
            S_XCHG: begin
                if (sd_done) begin
                    resp <= sd_rx;
                    state <= after_xchg;
                end
            end
            S_CMDSEQ: begin
                // seq_i: 0=0xFF 1=cmd 2..5=arg 6=crc 7..=応答待ち
                if (seq_i == 0) begin
                    seq_i <= 1; xchg(8'hFF, S_CMDSEQ);
                end else if (seq_i == 1) begin
                    seq_i <= 2; xchg(8'h40 | seq_cmd, S_CMDSEQ);
                end else if (seq_i < 6) begin
                    seq_i <= seq_i + 1'b1;
                    xchg(seq_arg[31:24], S_CMDSEQ);
                    seq_arg <= {seq_arg[23:0], 8'h00};
                end else if (seq_i == 6) begin
                    seq_i <= 7; xchg(seq_crc, S_CMDSEQ);
                end else if (resp[7] == 0) begin
                    if (gap) begin cs_r <= 0; xchg(8'hFF, S_GAP); end
                    else state <= cmd_after;
                end else if (seq_i < 15) begin
                    seq_i <= seq_i + 1'b1;
                    xchg(8'hFF, S_CMDSEQ);
                end else begin
                    state <= cmd_after;
                end
            end
            default: state <= S_IDLE;
            endcase
        end
    end
endmodule

`default_nettype wire
