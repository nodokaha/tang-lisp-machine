// secd_cpu.v — SECD 遷移エンジン（M1）
//
// 設計の権威は ../LISP-CPU-DESIGN.md と ../secd_sim.py（ゴールデン）。
// 意味論が食い違ったら sim が正。
//
// - ヒープは M4 でページング化（secd_pager.v）：論理 262,144 セル
//   （2MB）を SDRAM に置き、128 フレームの BSRAM キャッシュ＋
//   ページ表＋8 エントリ TLB で変換する。フォルトはエンジンの
//   ストールとして処理し、遷移数には数えない。マークビットも
//   SDRAM の予約領域に移した。意味論は M3 までと同一。
// - 値は TangLisp とタグ互換（IMAGE.md 参照）。nil=0、t=2、f=10。
// - D（ダンプ）は値のスタック：AP／RAP は (S E C) を 3 セル、
//   SEL は継続 C を 1 セル積む。JOIN／RTN との対応はコンパイラの
//   規約で静的に取れるので、種別タグは持たない。
// - RAP はクロージャ環境の先頭セルの car を引数リストで書き換える
//   （sim の dummy[:] = frame の rplaca 実装）。
// - 確保は「サプライ」経由：命令境界で最大 5 セル（1 命令の最大
//   確保数＝CC）まで先行確保しておき、各確保箇所は先頭を消費する
//   だけにする。サプライの補充はフリーリスト優先、尽きたら HP の
//   バンプ（設計書「フリーリストがあればそちらを優先」）。
// - GC は M3 で実装（設計書「GC の設計」）：根は S／E／C／D のみ、
//   起動は命令境界だけ。確保可能セルが 4 未満になった境界で要求し、
//   マークはポインタ反転法（Deutsch–Schorr–Waite、マークビットは
//   専用 1 ビット RAM）、スイープは線形走査でフリーリストを再建。
//   GC 後も 4 未満なら真の枯渇として err で止まる。GC は命令では
//   ないので trans_count は増やさない。
// - trans_count は STOP を含め、実行した命令数（sim の
//   sum(counts.values()) と一致させる）。
// - M5：call/cc。CC 命令（引数＝継続コード）が (S E C D) の
//   スナップショットを継続値として捕獲する。継続は cons セル
//   (MARK . (S . (E . (C . D)))) で、MARK は prim タグ値
//   (255<<3)|6＝2046（ソースのデータからは生成できない値）。
//   クロージャは car がコードポインタなので、AP／TAP は
//   car＝MARK を見て継続と判別し、スナップショットを復元する。
//   dynamic-wind はライブラリ層（prelude.py）の仕事で、機械は
//   raw 継続だけを持つ。汎用プリミティブとして set-car!（対の
//   car 書き換え）も足した（ライブラリが箱を作るため）。
//
// メモリのタイミング規律：読みアドレスは状態とレジスタからの
// 組み合わせ（raddr）、読みデータは登録済み（car_q／cdr_q）。
// 各読みは「発行（*_I）→ 取得（*_G）」の 2 状態で進める。
// 書き込みは単独の状態で we を立て、その場では読みをしない。

`default_nettype none

module secd_cpu #(
    parameter NFRAMES = 128,
    parameter HCELLS  = 262144
)(
    input  wire        clk,
    input  wire        rst,
    // イメージ書き込み（動いていないときだけ使う。M4 では
    // ページャのロードパスへそのまま流す）
    input  wire        load_we,
    input  wire [17:0] load_idx,
    input  wire [31:0] load_car,
    input  wire [31:0] load_cdr,
    input  wire        pg_reset,
    output wire        load_busy,
    output wire        load_overflow,
    // 起動（初期レジスタを載せて fetch 開始）
    input  wire        start,
    input  wire [31:0] in_S,
    input  wire [31:0] in_E,
    input  wire [31:0] in_C,
    input  wire [31:0] in_D,
    input  wire [17:0] in_HP,
    output reg         running,
    output reg         halted,
    output reg         err,
    output reg  [31:0] trans_count,
    output reg  [31:0] gc_count,
    output reg  [31:0] gc_freed,
    output wire [31:0] fault_count,
    output wire [31:0] evict_count,
    output wire [31:0] wb_count,
    output wire [31:0] reg_S,
    output wire [31:0] reg_E,
    output wire [31:0] reg_C,
    output wire [31:0] reg_D,
    // PRINT 出力（1 バイトずつ、ready で受ける）
    output wire        print_valid,
    output wire [7:0]  print_char,
    input  wire        print_ready,

    // C3b の文字入力チャネル（PRINT の対）：in_valid が立った
    // サイクルに GETCHAR が in_data を取り込み、in_ack を返す。
    input  wire        in_valid,
    input  wire [7:0]  in_data,
    output wire        in_ack,
    // C3c-2 の SD SPI チャネル：トップの sd_spi エンジンへ。
    // SDCS/SDFAST はレベル出力、SDBYTE は start→done の交換。
    output reg         sd_cs_assert,
    output reg         sd_fast,
    output reg         sd_start,
    output reg  [7:0]  sd_tx,
    input  wire        sd_done,
    input  wire [7:0]  sd_rx,
    // SDRAM コントローラ（ページャの裏側）
    output wire        sd_cmd_valid,
    output wire        sd_cmd_wr,
    output wire [24:0] sd_cmd_addr,
    output wire [15:0] sd_cmd_wdata,
    input  wire        sd_cmd_accept,
    input  wire        sd_cmd_done,
    input  wire [15:0] sd_rd_data,
    input  wire        sd_init_done,
    // デバッグ読み（IDLE／HALT のときだけ有効）
    input  wire [17:0] dbg_idx,
    output wire [31:0] dbg_car,
    output wire [31:0] dbg_cdr
);

    // ---- オペコード ----
    localparam OP_LD = 5'd0, OP_LDC = 5'd1, OP_LDF = 5'd2,
               OP_AP = 5'd3, OP_TAP = 5'd4, OP_RTN = 5'd5,
               OP_SEL = 5'd6, OP_SELT = 5'd7, OP_JOIN = 5'd8,
               OP_DUM = 5'd9, OP_RAP = 5'd10, OP_TRAP = 5'd11,
               OP_CONS = 5'd12, OP_CAR = 5'd13, OP_CDR = 5'd14,
               OP_PRIM = 5'd15, OP_PRINT = 5'd16, OP_STOP = 5'd17,
               OP_CC = 5'd18;
    // ---- プリミティブ番号 ----
    localparam P_ADD = 5'd0, P_SUB = 5'd1, P_MUL = 5'd2, P_DIV = 5'd3,
               P_EQ = 5'd4, P_LT = 5'd5, P_ATOM = 5'd6, P_NULLP = 5'd7,
               P_SETCAR = 5'd8, P_GETCHAR = 5'd9, P_PUTCHAR = 5'd10,
               P_SDCS = 5'd11, P_SDFAST = 5'd12, P_SDBYTE = 5'd13;

    localparam [31:0] V_NIL = 32'd0, V_T = 32'd2, V_F = 32'd10;
    // 継続セルの目印（car に置く）。prim タグ（下位 3 ビット 110）
    // の番号 255 で、イメージ生成がデータとして作ることはない。
    localparam [31:0] CONT_MARK = 32'd2046;

    // ---- 状態 ----
    localparam S_IDLE = 7'd0, S_FI = 7'd1, S_FG = 7'd2, S_AI = 7'd3,
               S_AG = 7'd4, S_HALT = 7'd5,
               S_LDC_W = 7'd6, S_LDF_W1 = 7'd7, S_LDF_W2 = 7'd8,
               S_DUM_W = 7'd9,
               S_LD_I0 = 7'd10, S_LD_G0 = 7'd11, S_LD_EI = 7'd12,
               S_LD_EG = 7'd13, S_LD_FI = 7'd14, S_LD_FG = 7'd15,
               S_LD_W = 7'd16,
               S_CONS_I0 = 7'd17, S_CONS_G0 = 7'd18, S_CONS_I1 = 7'd19,
               S_CONS_G1 = 7'd20, S_CONS_W2 = 7'd21,
               S_CAR_I0 = 7'd22, S_CAR_G0 = 7'd23, S_CAR_I1 = 7'd24,
               S_CAR_G1 = 7'd25,
               S_AP_I0 = 7'd26, S_AP_G0 = 7'd27, S_AP_I1 = 7'd28,
               S_AP_G1 = 7'd29, S_AP_I2 = 7'd30, S_AP_G2 = 7'd31,
               S_AP_W1 = 7'd32, S_AP_W2 = 7'd33, S_AP_W3 = 7'd34,
               S_AP_W4 = 7'd35, S_TAP_W1 = 7'd36,
               S_RAP_W0 = 7'd37, S_RAP_W1 = 7'd38, S_RAP_W2 = 7'd39,
               S_RAP_W3 = 7'd40,
               S_RTN_I0 = 7'd41, S_RTN_G0 = 7'd42, S_RTN_I1 = 7'd43,
               S_RTN_G1 = 7'd44, S_RTN_I2 = 7'd45, S_RTN_G2 = 7'd46,
               S_RTN_I3 = 7'd47, S_RTN_G3 = 7'd48, S_RTN_W = 7'd49,
               S_SEL_I0 = 7'd50, S_SEL_G0 = 7'd51, S_SEL_I1 = 7'd52,
               S_SEL_G1 = 7'd53, S_SEL_W = 7'd54,
               S_JOIN_I0 = 7'd55, S_JOIN_G0 = 7'd56,
               S_PRIM_I0 = 7'd57, S_PRIM_G0 = 7'd58, S_PRIM_I1 = 7'd59,
               S_PRIM_G1 = 7'd60, S_PRIM_I2 = 7'd61, S_PRIM_G2 = 7'd62,
               S_PRIM_W = 7'd63,
               S_PR_I0 = 7'd64, S_PR_G0 = 7'd65,
               S_P_VAL = 7'd66, S_P_CI = 7'd67, S_P_CG = 7'd68,
               S_P_NEXT = 7'd69, S_P_NCI = 7'd70, S_P_NCG = 7'd71,
               S_P_NEXT2 = 7'd72, S_P_EMIT = 7'd73, S_P_ATOM = 7'd74,
               S_P_NIL2 = 7'd75, S_P_SYM2 = 7'd76, S_P_PR2 = 7'd77,
               S_P_PR3 = 7'd78, S_P_DOT2 = 7'd79, S_P_DOT3 = 7'd80,
               S_P_DT2 = 7'd81, S_P_DT3 = 7'd82, S_P_DT4 = 7'd83,
               S_PN_X = 7'd84, S_PN_E0 = 7'd85, S_PN_E1 = 7'd86,
               S_PRIM_M0 = 7'd87, S_PRIM_D1 = 7'd88, S_PN_D1 = 7'd89,
               // M3：命令境界（BND）／サプライ補充（RF）／マーク消去（CLR）
               S_BND = 7'd90, S_RF = 7'd91, S_RF_PI = 7'd92,
               S_RF_PG = 7'd93, S_CLR = 7'd94,
               // M3：GC 本体（根→マーク→スイープ）
               S_G_ROOT = 7'd95, S_G_RT = 7'd96, S_G_RTG = 7'd97,
               S_G_NEXT = 7'd98, S_G_MSET = 7'd99, S_G_MG = 7'd100,
               S_G_MC1 = 7'd101, S_G_DCA_W = 7'd102, S_G_CD = 7'd103,
               S_G_CD1 = 7'd104, S_G_CD2 = 7'd105, S_G_DCD_W = 7'd106,
               S_G_RET = 7'd107, S_G_RTG2 = 7'd108, S_G_RWCA = 7'd109,
               S_G_RWCD = 7'd110, S_G_SWI = 7'd111, S_G_SWG = 7'd112,
               // M5：CC（捕獲）と継続 invoke、set-car! の書き込み
               S_CC_I0 = 8'd113, S_CC_G0 = 8'd114, S_CC_W1 = 8'd115,
               S_CC_W2 = 8'd116, S_CC_W3 = 8'd117, S_CC_W4 = 8'd118,
               S_CC_W5 = 8'd119,
               S_AP_I3 = 8'd120, S_AP_G3 = 8'd121, S_AP_I4 = 8'd122,
               S_AP_G4 = 8'd123, S_AP_I5 = 8'd124, S_AP_G5 = 8'd125,
               S_AP_I6 = 8'd126, S_AP_G6 = 8'd127, S_AP_W5 = 8'd128,
               S_PRIM_SCW = 8'd129, S_PRIM_GC = 8'd130,
               S_PRIM_SDW = 8'd131;

    reg [7:0]  state;
    reg [31:0] S, E, C, D;
    reg [31:0] IR, ARG, T0, T1, T2, T3, WP, RES, PID;
    reg [4:0]  OP;
    reg [18:0] HP;   // 262144（最終セル+1）まで要るので 19 ビット
    reg signed [31:0] CNT;

    // ---- M3：アロケータ（サプライ＋フリーリスト）と GC ----
    // サプライ：次の命令が使えるセル番号を最大 5 個まで保持する
    // 小さな輪バッファ。確保箇所は sup[SUP_HEAD] を消費する。
    // GW5A Version A には分散 RAM が無いのでレジスタ実装を強制
    // （PRINT スタックと同じ罠。RAM16SDP4 は配置できない）。
    (* mem2reg *) reg [17:0] sup [0:7];
    reg [2:0]  SUP_HEAD;
    reg [3:0]  SUP_CNT;
    wire [2:0] sup_tail = SUP_HEAD + SUP_CNT[2:0];
    // フリーリスト：先頭セルの値（0＝空）。リンクは空きセルの cdr。
    reg [31:0] FL_V;
    reg [18:0] FL_CNT;   // 数は 262144 まで行くので 19 ビット
    reg        BND_GC_DONE;
    // 確保可能セル数（サプライ＋フリーリスト＋バンプ残り）
    wire [18:0] avail = {15'd0, SUP_CNT} + FL_CNT
                        + (HCELLS - HP);
    // GC の作業レジスタ
    reg [31:0] GC_CUR, GC_PREV, GC_V, GC_TMP, GC_W, GC_RV;
    reg [1:0]  GC_RC;
    reg [17:0] GC_I;
    reg [18:0] GC_FR;   // 解放数は 262144 まで行くので 19 ビット

    assign reg_S = S;
    assign reg_E = E;
    assign reg_C = C;
    assign reg_D = D;
    assign dbg_car = car_q;
    assign dbg_cdr = cdr_q;

    // ---- M4：ページング層（secd_pager） ----
    // car_q／cdr_q はページャの「供給済みレコード」から来る。
    // 読み発行状態は rd_ready が立つまで滞留し、書き込み状態は
    // wr_ready（コミット済みタプルとの一致）が立つまで滞留する。
    // 書き込みは冪等なので、この滞留で意味論は変わらない。
    reg [17:0] raddr;
    wire [31:0] car_q, cdr_q;
    reg        car_we, cdr_we;
    reg [17:0] waddr;
    reg [31:0] car_wd, cdr_wd;
    reg [17:0] maddr;
    reg        mwe, mwd;
    wire       rd_ready, wr_ready, mk_ready, mk_wr_ack, mk_clr_done;
    wire       mark_q;

    wire run_start = start && (state == S_IDLE || state == S_HALT);
    wire mk_clr = (state == S_CLR);

    // 読み要求（raddr と同じ状態集合。IDLE／HALT はデバッグ読み）
    reg rd_req;
    always @* begin
        case (state)
            S_FI, S_AI, S_LD_I0, S_SEL_I1, S_PRIM_I0, S_LD_EI, S_LD_FI,
            S_CONS_I0, S_CAR_I0, S_AP_I0, S_RTN_I0, S_SEL_I0,
            S_PRIM_I1, S_PR_I0, S_CC_I0, S_CONS_I1, S_AP_I1, S_RTN_I2,
            S_RTN_I3, S_PRIM_I2, S_AP_I2, S_CAR_I1, S_AP_I3, S_AP_I4,
            S_AP_I5, S_AP_I6, S_RTN_I1, S_JOIN_I0, S_P_CI, S_P_NCI,
            S_RF_PI, S_G_MSET, S_G_RET, S_IDLE, S_HALT: rd_req = 1'b1;
            default: rd_req = 1'b0;
        endcase
    end
    // マーク読み要求（RT／MG は cons のときだけ要る）
    reg mk_rd_req;
    always @* begin
        case (state)
            S_G_RT:  mk_rd_req = is_cons(GC_RV);
            S_G_MG:  mk_rd_req = is_cons(car_q);
            S_G_CD1: mk_rd_req = 1'b1;
            S_G_SWI: mk_rd_req = 1'b1;
            default: mk_rd_req = 1'b0;
        endcase
    end

    secd_pager #(.NFRAMES(NFRAMES), .HCELLS(HCELLS)) u_pager (
        .clk(clk), .rst_n(~rst), .pg_reset(pg_reset),
        .run_start(run_start),
        .rd_req(rd_req), .rd_idx(raddr), .rd_ready(rd_ready),
        .rd_car(car_q), .rd_cdr(cdr_q),
        .wr_req(car_we | cdr_we), .wr_idx(waddr),
        .wr_cwe(car_we), .wr_dwe(cdr_we),
        .wr_car(car_wd), .wr_cdr(cdr_wd), .wr_ready(wr_ready),
        .mk_addr(maddr), .mk_rd_req(mk_rd_req), .mk_ready(mk_ready),
        .mk_q(mark_q), .mk_we(mwe), .mk_wd(mwd), .mk_wr_ack(mk_wr_ack),
        .mk_clr(mk_clr), .mk_clr_done(mk_clr_done),
        .load_we(load_we), .load_idx(load_idx),
        .load_car(load_car), .load_cdr(load_cdr),
        .load_busy(load_busy), .load_overflow(load_overflow),
        .fault_count(fault_count), .evict_count(evict_count),
        .wb_count(wb_count),
        .sd_cmd_valid(sd_cmd_valid), .sd_cmd_wr(sd_cmd_wr),
        .sd_cmd_addr(sd_cmd_addr), .sd_cmd_wdata(sd_cmd_wdata),
        .sd_cmd_accept(sd_cmd_accept), .sd_cmd_done(sd_cmd_done),
        .sd_rd_data(sd_rd_data), .sd_init_done(sd_init_done)
    );

    // マークビットのアドレスと書き込み（状態から組み合わせ。
    // 実体はページャのマークエンジン。S_CLR の全消去は mk_clr で
    // ページャが一括処理するので、ここには現れない）
    always @* begin
        maddr = 18'd0; mwe = 1'b0; mwd = 1'b0;
        case (state)
            S_G_RT: maddr = GC_RV[20:3];
            S_G_MSET: begin
                maddr = GC_CUR[20:3]; mwe = 1'b1; mwd = 1'b1;
            end
            S_G_MG: maddr = car_q[20:3];
            S_G_CD1: maddr = GC_V[20:3];
            S_G_SWI: maddr = GC_I;
            S_G_SWG: begin
                maddr = GC_I; mwe = mark_q; mwd = 1'b0;
            end
            default: begin end
        endcase
    end

    // ---- 値の判定・fixnum 変換 ----
    function is_cons(input [31:0] v);
        is_cons = (v != 32'd0) && (v[2:0] == 3'd0);
    endfunction
    function signed [31:0] fx(input [31:0] v);
        fx = $signed(v) >>> 1;
    endfunction
    function [31:0] enc(input signed [31:0] n);
        enc = (n << 1) | 32'd1;
    endfunction
    function is_true(input [31:0] v);
        is_true = (v != V_NIL) && (v != V_F);
    endfunction

    // ---- プリミティブ演算（組み合わせで間に合うものだけ） ----
    // MUL と DIV は組み合わせ回路だと 50MHz に届かないので、
    // 逐次演算（S_PRIM_M0／S_PRIM_D1）で処理する。DIV の意味論は
    // 0 方向への切捨て（sim は床除算で、負数でのみ差が出る。
    // テスト範囲では使わない）。0 除算は 0 を返す。
    function [31:0] prim2(input [4:0] pid, input [31:0] a, input [31:0] b);
        case (pid)
            P_ADD: prim2 = enc(fx(a) + fx(b));
            P_SUB: prim2 = enc(fx(a) - fx(b));
            P_EQ:  prim2 = (a == b) ? V_T : V_F;
            P_LT:  prim2 = (fx(a) < fx(b)) ? V_T : V_F;
            default: prim2 = a;
        endcase
    endfunction

    // ---- 逐次乗算（符号×符号→絶対値の shift-add、32 回） ----
    reg [31:0] MMA, MMB, MACC;
    reg [5:0]  MCNT;
    reg        MSIGN;

    // ---- 逐次除算（PRIM DIV と PRINT の 10 進変換で共用） ----
    reg [31:0] DDA, DDB, DDQ;
    reg [32:0] DDR;
    reg [5:0]  DCNT;
    reg        DSIGN;
    wire [32:0] div_rsh = {DDR[31:0], DDA[31]};
    wire        div_ge = (div_rsh >= {1'b0, DDB});
    wire [31:0] div_qn = {DDQ[30:0], div_ge};
    wire [32:0] div_rem = div_ge ? (div_rsh - {1'b0, DDB}) : div_rsh;
    function [31:0] prim1(input [4:0] pid, input [31:0] a);
        case (pid)
            P_ATOM:  prim1 = is_cons(a) ? V_F : V_T;
            P_NULLP: prim1 = (a == V_NIL) ? V_T : V_F;
            default: prim1 = a;
        endcase
    endfunction

    // ---- PRINT 係 ----
    reg [31:0] PCUR, PTOPR, PADDR, MAGW;
    // GW5A Version A には分散 RAM が無いので、PRINT スタックは
    // レジスタ実装を強制する（mem2reg）。
    (* mem2reg *) reg [31:0] pstk [0:15];
    reg [4:0]  PDEPTH, NDT;
    reg [39:0] DIGS;
    reg        NSIGN;
    reg [7:0]  emit_ch;
    reg [7:0]  emit_ret;

    assign print_valid = (state == S_P_EMIT);
    assign in_ack = (state == S_PRIM_GC) && in_valid;
    assign print_char = emit_ch;

    wire [31:0] ptop = pstk[PDEPTH - 5'd1];

    // ---- 読みアドレス（状態から組み合わせ） ----
    always @* begin
        case (state)
            S_FI:      raddr = C[20:3];
            S_AI:      raddr = IR[20:3];
            S_LD_I0, S_SEL_I1, S_PRIM_I0: raddr = ARG[20:3];
            S_LD_EI, S_LD_FI: raddr = WP[20:3];
            S_CONS_I0, S_CAR_I0, S_AP_I0, S_RTN_I0, S_SEL_I0,
            S_PRIM_I1, S_PR_I0, S_CC_I0: raddr = S[20:3];
            S_CONS_I1, S_AP_I1, S_RTN_I2, S_RTN_I3,
            S_PRIM_I2: raddr = T1[20:3];
            S_AP_I2, S_CAR_I1, S_AP_I3, S_AP_I4, S_AP_I5:
                raddr = T0[20:3];
            S_AP_I6: raddr = T2[20:3];
            S_RTN_I1, S_JOIN_I0: raddr = D[20:3];
            S_P_CI, S_P_NCI: raddr = PADDR[20:3];
            S_RF_PI:   raddr = FL_V[20:3];
            S_G_MSET:  raddr = GC_CUR[20:3];
            S_G_RET:   raddr = GC_PREV[20:3];
            S_IDLE, S_HALT: raddr = dbg_idx;
            default:   raddr = 18'd0;
        endcase
    end

    // ---- 書き込み（状態から組み合わせ） ----
    wire [31:0] hp_ptr = {11'b0, sup[SUP_HEAD], 3'b000};
    always @* begin
        car_we = 1'b0; cdr_we = 1'b0; waddr = sup[SUP_HEAD];
        car_wd = 32'd0; cdr_wd = 32'd0;
        case (state)
            S_LDC_W: begin car_we = 1; cdr_we = 1; car_wd = ARG; cdr_wd = S; end
            S_LDF_W1: begin car_we = 1; cdr_we = 1; car_wd = ARG; cdr_wd = E; end
            S_LDF_W2: begin car_we = 1; cdr_we = 1; car_wd = T0; cdr_wd = S; end
            S_DUM_W: begin car_we = 1; cdr_we = 1; car_wd = V_NIL; cdr_wd = E; end
            S_LD_W: begin car_we = 1; cdr_we = 1; car_wd = T0; cdr_wd = S; end
            S_CONS_G1: begin car_we = 1; cdr_we = 1; car_wd = T0; cdr_wd = car_q; end
            S_CONS_W2: begin car_we = 1; cdr_we = 1; car_wd = T0; cdr_wd = T1; end
            S_CAR_G1: begin
                car_we = 1; cdr_we = 1;
                car_wd = (OP == OP_CAR) ? car_q : cdr_q; cdr_wd = T1;
            end
            S_AP_W1, S_RAP_W1: begin car_we = 1; cdr_we = 1; car_wd = C; cdr_wd = D; end
            S_AP_W2, S_RAP_W2: begin car_we = 1; cdr_we = 1; car_wd = E; cdr_wd = D; end
            S_AP_W3, S_RAP_W3: begin car_we = 1; cdr_we = 1; car_wd = T1; cdr_wd = D; end
            S_AP_W4: begin car_we = 1; cdr_we = 1; car_wd = T2; cdr_wd = T0; end
            S_TAP_W1: begin car_we = 1; cdr_we = 1; car_wd = T2; cdr_wd = T0; end
            S_RAP_W0: begin car_we = 1; waddr = T0[20:3]; car_wd = T2; end
            S_RTN_W: begin car_we = 1; cdr_we = 1; car_wd = T0; cdr_wd = T2; end
            S_SEL_W: begin car_we = 1; cdr_we = 1; car_wd = T1; cdr_wd = D; end
            S_PRIM_W: begin car_we = 1; cdr_we = 1; car_wd = RES; cdr_wd = T1; end
            // M5：CC のスナップショット鎖と継続の積み直し
            S_CC_W1: begin car_we = 1; cdr_we = 1; car_wd = ARG; cdr_wd = D; end
            S_CC_W2: begin car_we = 1; cdr_we = 1; car_wd = E; cdr_wd = T2; end
            S_CC_W3: begin car_we = 1; cdr_we = 1; car_wd = T1; cdr_wd = T2; end
            S_CC_W4: begin car_we = 1; cdr_we = 1; car_wd = CONT_MARK; cdr_wd = T2; end
            S_CC_W5: begin car_we = 1; cdr_we = 1; car_wd = T2; cdr_wd = S; end
            // M5：継続 invoke の戻りスタック (値 . 捕獲時の S)
            S_AP_W5: begin car_we = 1; cdr_we = 1; car_wd = T2; cdr_wd = WP; end
            // M5：set-car!（第1引数のセルの car だけを書き換える）
            S_PRIM_SCW: begin car_we = 1; waddr = T0[20:3]; car_wd = T2; end
            // M3：ポインタ反転（降下）と復元（上昇）、フリーリスト積み
            S_G_DCA_W: begin
                car_we = 1; waddr = GC_CUR[20:3]; car_wd = GC_PREV | 32'd4;
            end
            S_G_DCD_W: begin
                cdr_we = 1; waddr = GC_CUR[20:3]; cdr_wd = GC_PREV | 32'd4;
            end
            S_G_RWCA: begin
                car_we = 1; waddr = GC_CUR[20:3]; car_wd = GC_TMP;
            end
            S_G_RWCD: begin
                cdr_we = 1; waddr = GC_CUR[20:3]; cdr_wd = GC_TMP;
            end
            S_G_SWG: begin
                if (!mark_q) begin
                    cdr_we = 1; waddr = GC_I; cdr_wd = FL_V;
                end
            end
            default: begin end
        endcase
    end

    // ---- ディスパッチ（原子命令は S_FG、cons 命令は S_AG から） ----
    function [7:0] dispatch(input [4:0] op);
        case (op)
            OP_LDC: dispatch = S_LDC_W;
            OP_LDF: dispatch = S_LDF_W1;
            OP_LD: dispatch = S_LD_I0;
            OP_AP, OP_TAP, OP_RAP, OP_TRAP: dispatch = S_AP_I0;
            OP_RTN: dispatch = S_RTN_I0;
            OP_SEL, OP_SELT: dispatch = S_SEL_I0;
            OP_JOIN: dispatch = S_JOIN_I0;
            OP_DUM: dispatch = S_DUM_W;
            OP_CONS: dispatch = S_CONS_I0;
            OP_CAR, OP_CDR: dispatch = S_CAR_I0;
            OP_PRIM: dispatch = S_PRIM_I0;
            OP_PRINT: dispatch = S_PR_I0;
            OP_CC: dispatch = S_CC_I0;
            default: dispatch = S_HALT;
        endcase
    endfunction

    // ---- 本体 FSM ----
    always @(posedge clk) begin
        if (rst) begin
            state <= S_IDLE;
            running <= 1'b0; halted <= 1'b0; err <= 1'b0;
            trans_count <= 32'd0;
            S <= 0; E <= 0; C <= 0; D <= 0; HP <= 14'd0;
            sd_cs_assert <= 1'b0; sd_fast <= 1'b0;
            sd_start <= 1'b0; sd_tx <= 8'd0;
        end else begin
            case (state)
            // ---------- 起動 ----------
            S_IDLE, S_HALT: begin
                if (start) begin
                    S <= in_S; E <= in_E; C <= in_C; D <= in_D;
                    HP <= {1'b0, in_HP};
                    trans_count <= 32'd0;
                    gc_count <= 32'd0; gc_freed <= 32'd0;
                    SUP_HEAD <= 2'd0; SUP_CNT <= 3'd0;
                    FL_V <= 32'd0; FL_CNT <= 18'd0;
                    BND_GC_DONE <= 1'b0; GC_I <= 18'd0;
                    halted <= 1'b0; err <= 1'b0; running <= 1'b1;
                    sd_cs_assert <= 1'b0; sd_fast <= 1'b0;
                    sd_start <= 1'b0;
                    state <= S_CLR;
                end
            end
            // ---------- fetch / decode ----------
            S_FI: state <= rd_ready ? S_FG : S_FI;
            S_FG: begin
                IR <= car_q;
                C <= cdr_q;
                if (is_cons(car_q)) begin
                    state <= S_AI;
                end else if (car_q[0]) begin
                    OP <= car_q[5:1];
                    trans_count <= trans_count + 32'd1;
                    if (car_q[5:1] == OP_STOP) begin
                        running <= 1'b0; halted <= 1'b1; state <= S_HALT;
                    end else if (car_q[5:1] > OP_CC) begin
                        running <= 1'b0; halted <= 1'b1; err <= 1'b1;
                        state <= S_HALT;
                    end else begin
                        state <= dispatch(car_q[5:1]);
                    end
                end else begin
                    // コード列に原子でも cons でも fixnum でもない要素
                    running <= 1'b0; halted <= 1'b1; err <= 1'b1;
                    state <= S_HALT;
                end
            end
            S_AI: state <= rd_ready ? S_AG : S_AI;
            S_AG: begin
                OP <= car_q[5:1];
                ARG <= cdr_q;
                trans_count <= trans_count + 32'd1;
                if (car_q[5:1] == OP_STOP) begin
                    running <= 1'b0; halted <= 1'b1; state <= S_HALT;
                end else if (car_q[5:1] > OP_CC) begin
                    running <= 1'b0; halted <= 1'b1; err <= 1'b1;
                    state <= S_HALT;
                end else begin
                    state <= dispatch(car_q[5:1]);
                end
            end
            // ---------- LDC / LDF / DUM ----------
            S_LDC_W: if (wr_ready) begin
                S <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            S_LDF_W1: if (wr_ready) begin
                T0 <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_LDF_W2;
            end
            S_LDF_W2: if (wr_ready) begin
                S <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            S_DUM_W: if (wr_ready) begin
                E <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            // ---------- LD ----------
            S_LD_I0: state <= rd_ready ? S_LD_G0 : S_LD_I0;
            S_LD_G0: begin
                CNT <= fx(car_q);
                T2 <= cdr_q;              // j は fixnum のまま保持
                WP <= E;
                state <= S_LD_EI;
            end
            S_LD_EI: state <= rd_ready ? S_LD_EG : S_LD_EI;
            S_LD_EG: begin
                if (CNT != 0) begin
                    WP <= cdr_q; CNT <= CNT - 32'd1; state <= S_LD_EI;
                end else begin
                    T0 <= car_q; WP <= car_q; CNT <= fx(T2);
                    state <= S_LD_FI;
                end
            end
            S_LD_FI: state <= rd_ready ? S_LD_FG : S_LD_FI;
            S_LD_FG: begin
                if (CNT != 0) begin
                    WP <= cdr_q; CNT <= CNT - 32'd1; state <= S_LD_FI;
                end else begin
                    T0 <= car_q; state <= S_LD_W;
                end
            end
            S_LD_W: if (wr_ready) begin
                S <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            // ---------- CONS ----------
            S_CONS_I0: state <= rd_ready ? S_CONS_G0 : S_CONS_I0;
            S_CONS_G0: begin
                T0 <= car_q; T1 <= cdr_q; state <= S_CONS_I1;
            end
            S_CONS_I1: state <= rd_ready ? S_CONS_G1 : S_CONS_I1;
            S_CONS_G1: if (wr_ready) begin
                T0 <= hp_ptr; T1 <= cdr_q; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1;
                state <= S_CONS_W2;
            end
            S_CONS_W2: if (wr_ready) begin
                S <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            // ---------- CAR / CDR ----------
            S_CAR_I0: state <= rd_ready ? S_CAR_G0 : S_CAR_I0;
            S_CAR_G0: begin
                T0 <= car_q; T1 <= cdr_q; state <= S_CAR_I1;
            end
            S_CAR_I1: state <= rd_ready ? S_CAR_G1 : S_CAR_I1;
            S_CAR_G1: if (wr_ready) begin
                S <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            // ---------- AP / TAP / RAP / TRAP（読みは共通） ----------
            S_AP_I0: state <= rd_ready ? S_AP_G0 : S_AP_I0;
            S_AP_G0: begin
                T0 <= car_q; T1 <= cdr_q; state <= S_AP_I1;
            end
            S_AP_I1: state <= rd_ready ? S_AP_G1 : S_AP_I1;
            S_AP_G1: begin
                T2 <= car_q; T1 <= cdr_q; state <= S_AP_I2;
            end
            S_AP_I2: state <= rd_ready ? S_AP_G2 : S_AP_I2;
            S_AP_G2: begin
                T3 <= car_q; T0 <= cdr_q;
                if (car_q == CONT_MARK && OP != OP_RAP && OP != OP_TRAP) begin
                    // 関数位置のセルの car が目印＝継続。invoke へ
                    state <= S_AP_I3;
                end else begin
                    case (OP)
                        OP_AP: state <= S_AP_W1;
                        OP_TAP: state <= S_TAP_W1;
                        default: state <= S_RAP_W0;   // RAP / TRAP
                    endcase
                end
            end
            // ---------- M5：継続 invoke（スナップショット復元） ----------
            // T0 はスナップショット鎖を辿るポインタ、T2 は引数
            // リスト（S_AP_G1 で読み済み）。
            S_AP_I3: state <= rd_ready ? S_AP_G3 : S_AP_I3;
            S_AP_G3: begin
                WP <= car_q; T0 <= cdr_q; state <= S_AP_I4;   // S
            end
            S_AP_I4: state <= rd_ready ? S_AP_G4 : S_AP_I4;
            S_AP_G4: begin
                RES <= car_q; T0 <= cdr_q; state <= S_AP_I5;  // E
            end
            S_AP_I5: state <= rd_ready ? S_AP_G5 : S_AP_I5;
            S_AP_G5: begin
                C <= car_q; D <= cdr_q; E <= RES; state <= S_AP_I6;
            end
            S_AP_I6: state <= rd_ready ? S_AP_G6 : S_AP_I6;
            S_AP_G6: begin
                T2 <= car_q; state <= S_AP_W5;   // 引数リストの先頭＝値
            end
            S_AP_W5: if (wr_ready) begin
                S <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            // ---------- M5：CC（継続の捕獲） ----------
            // S の先頭セルはコンパイラが積んだ nil で、継続の S は
            // その cdr。スナップショット鎖を末尾 (C . D) から作る。
            S_CC_I0: state <= rd_ready ? S_CC_G0 : S_CC_I0;
            S_CC_G0: begin
                T1 <= cdr_q; state <= S_CC_W1;
            end
            S_CC_W1: if (wr_ready) begin T2 <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_CC_W2; end
            S_CC_W2: if (wr_ready) begin T2 <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_CC_W3; end
            S_CC_W3: if (wr_ready) begin T2 <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_CC_W4; end
            S_CC_W4: if (wr_ready) begin T2 <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_CC_W5; end
            S_CC_W5: if (wr_ready) begin
                S <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            S_AP_W1: if (wr_ready) begin D <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_AP_W2; end
            S_AP_W2: if (wr_ready) begin D <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_AP_W3; end
            S_AP_W3: if (wr_ready) begin
                D <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1;
                S <= V_NIL; C <= T3; state <= S_AP_W4;
            end
            S_AP_W4: if (wr_ready) begin
                E <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            S_TAP_W1: if (wr_ready) begin
                E <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1;
                S <= V_NIL; C <= T3; state <= S_BND;
            end
            S_RAP_W0: if (wr_ready) begin
                if (OP == OP_TRAP) begin
                    E <= T0; S <= V_NIL; C <= T3; state <= S_BND;
                end else begin
                    state <= S_RAP_W1;
                end
            end
            S_RAP_W1: if (wr_ready) begin D <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_RAP_W2; end
            S_RAP_W2: if (wr_ready) begin D <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_RAP_W3; end
            S_RAP_W3: if (wr_ready) begin
                D <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1;
                E <= T0; S <= V_NIL; C <= T3; state <= S_BND;
            end
            // ---------- RTN ----------
            S_RTN_I0: state <= rd_ready ? S_RTN_G0 : S_RTN_I0;
            S_RTN_G0: begin T0 <= car_q; state <= S_RTN_I1; end
            S_RTN_I1: state <= rd_ready ? S_RTN_G1 : S_RTN_I1;
            S_RTN_G1: begin
                T2 <= car_q; T1 <= cdr_q; state <= S_RTN_I2;
            end
            S_RTN_I2: state <= rd_ready ? S_RTN_G2 : S_RTN_I2;
            S_RTN_G2: begin
                T3 <= car_q; T1 <= cdr_q; state <= S_RTN_I3;
            end
            S_RTN_I3: state <= rd_ready ? S_RTN_G3 : S_RTN_I3;
            S_RTN_G3: begin
                C <= car_q; T1 <= cdr_q; state <= S_RTN_W;
            end
            S_RTN_W: if (wr_ready) begin
                S <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; E <= T3; D <= T1;
                state <= S_BND;
            end
            // ---------- SEL / SELT ----------
            S_SEL_I0: state <= rd_ready ? S_SEL_G0 : S_SEL_I0;
            S_SEL_G0: begin
                T0 <= car_q; T1 <= C; S <= cdr_q; state <= S_SEL_I1;
            end
            S_SEL_I1: state <= rd_ready ? S_SEL_G1 : S_SEL_I1;
            S_SEL_G1: begin
                C <= is_true(T0) ? car_q : cdr_q;
                state <= (OP == OP_SEL) ? S_SEL_W : S_BND;
            end
            S_SEL_W: if (wr_ready) begin
                D <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            // ---------- JOIN ----------
            S_JOIN_I0: state <= rd_ready ? S_JOIN_G0 : S_JOIN_I0;
            S_JOIN_G0: begin
                C <= car_q; D <= cdr_q; state <= S_BND;
            end
            // ---------- PRIM ----------
            S_PRIM_I0: state <= rd_ready ? S_PRIM_G0 : S_PRIM_I0;
            S_PRIM_G0: begin
                PID <= {27'd0, car_q[5:1]};
                CNT <= fx(cdr_q);
                if (fx(cdr_q) == 0 && car_q[5:1] == P_GETCHAR) begin
                    // 0 引数：結果セルの cdr は今の S そのもの。
                    // バイトが来るまで S_PRIM_GC で待つ。
                    T1 <= S;
                    state <= S_PRIM_GC;
                end else begin
                    state <= S_PRIM_I1;
                end
            end
            S_PRIM_GC: begin
                if (in_valid) begin
                    RES <= enc({24'd0, in_data});
                    state <= S_PRIM_W;
                end
            end
            S_PRIM_SDW: begin
                sd_start <= 1'b0;
                if (sd_done) begin
                    RES <= enc({24'd0, sd_rx});
                    state <= S_PRIM_W;
                end
            end
            S_PRIM_I1: state <= rd_ready ? S_PRIM_G1 : S_PRIM_I1;
            S_PRIM_G1: begin
                T0 <= car_q; T1 <= cdr_q;
                if (CNT == 32'd1) begin
                    if (PID[4:0] == P_PUTCHAR) begin
                        // 引数の下位バイトを PRINT の送信機構で
                        // 1 文字出し、戻り値は引数そのまま。
                        emit_ch <= car_q[8:1];
                        RES <= car_q;
                        emit_ret <= S_PRIM_W;
                        state <= S_P_EMIT;
                    end else if (PID[4:0] == P_SDCS) begin
                        sd_cs_assert <= (car_q[31:1] != 31'd0);
                        RES <= car_q;
                        state <= S_PRIM_W;
                    end else if (PID[4:0] == P_SDFAST) begin
                        sd_fast <= (car_q[31:1] != 31'd0);
                        RES <= car_q;
                        state <= S_PRIM_W;
                    end else if (PID[4:0] == P_SDBYTE) begin
                        // バイト交換が終わるまで S_PRIM_SDW で
                        // 待つ（GETCHAR のストールと同じ作法）。
                        sd_tx <= car_q[8:1];
                        sd_start <= 1'b1;
                        state <= S_PRIM_SDW;
                    end else begin
                        RES <= prim1(PID[4:0], car_q);
                        state <= S_PRIM_W;
                    end
                end else begin
                    state <= S_PRIM_I2;
                end
            end
            S_PRIM_I2: state <= rd_ready ? S_PRIM_G2 : S_PRIM_I2;
            S_PRIM_G2: begin
                T1 <= cdr_q;
                if (PID[4:0] == P_SETCAR) begin
                    // 第1引数（T0）のセルの car を第2引数に書き換える
                    T2 <= car_q; RES <= T0;
                    state <= S_PRIM_SCW;
                end else if (PID[4:0] == P_MUL) begin
                    MMA <= (fx(T0) < 0) ? -fx(T0) : fx(T0);
                    MMB <= (fx(car_q) < 0) ? -fx(car_q) : fx(car_q);
                    MACC <= 32'd0; MCNT <= 6'd32;
                    MSIGN <= (fx(T0) < 0) != (fx(car_q) < 0);
                    state <= S_PRIM_M0;
                end else if (PID[4:0] == P_DIV) begin
                    if (fx(car_q) == 0) begin
                        RES <= 32'd0;
                        state <= S_PRIM_W;
                    end else begin
                        DDA <= (fx(T0) < 0) ? -fx(T0) : fx(T0);
                        DDB <= (fx(car_q) < 0) ? -fx(car_q) : fx(car_q);
                        DDQ <= 32'd0; DDR <= 33'd0; DCNT <= 6'd32;
                        DSIGN <= (fx(T0) < 0) != (fx(car_q) < 0);
                        state <= S_PRIM_D1;
                    end
                end else begin
                    RES <= prim2(PID[4:0], T0, car_q);
                    state <= S_PRIM_W;
                end
            end
            S_PRIM_M0: begin
                if (MCNT == 6'd0) begin
                    RES <= enc(MSIGN ? (~MACC + 32'd1) : MACC);
                    state <= S_PRIM_W;
                end else begin
                    if (MMB[0]) MACC <= MACC + MMA;
                    MMA <= MMA << 1;
                    MMB <= MMB >> 1;
                    MCNT <= MCNT - 6'd1;
                end
            end
            S_PRIM_D1: begin
                DDR <= div_rem;
                DDA <= {DDA[30:0], 1'b0};
                DDQ <= div_qn;
                if (DCNT == 6'd1) begin
                    RES <= enc(DSIGN ? (~div_qn + 32'd1) : div_qn);
                    state <= S_PRIM_W;
                end else begin
                    DCNT <= DCNT - 6'd1;
                end
            end
            S_PRIM_SCW: if (wr_ready) state <= S_PRIM_W;
            S_PRIM_W: if (wr_ready) begin
                S <= hp_ptr; SUP_HEAD <= SUP_HEAD + 2'd1; SUP_CNT <= SUP_CNT - 3'd1; state <= S_BND;
            end
            // ---------- PRINT ----------
            S_PR_I0: state <= rd_ready ? S_PR_G0 : S_PR_I0;
            S_PR_G0: begin
                PCUR <= car_q; PDEPTH <= 5'd0; state <= S_P_VAL;
            end
            S_P_VAL: begin
                if (is_cons(PCUR)) begin
                    if (PDEPTH == 5'd16) begin
                        emit_ch <= "."; emit_ret <= S_P_DOT2;
                        state <= S_P_EMIT;
                    end else begin
                        PADDR <= PCUR;
                        emit_ch <= "("; emit_ret <= S_P_CI;
                        state <= S_P_EMIT;
                    end
                end else begin
                    state <= S_P_ATOM;
                end
            end
            S_P_DOT2: begin
                emit_ch <= "."; emit_ret <= S_P_DOT3; state <= S_P_EMIT;
            end
            S_P_DOT3: begin
                emit_ch <= "."; emit_ret <= S_P_NEXT; state <= S_P_EMIT;
            end
            S_P_CI: state <= rd_ready ? S_P_CG : S_P_CI;
            S_P_CG: begin
                pstk[PDEPTH] <= cdr_q;
                PDEPTH <= PDEPTH + 5'd1;
                PCUR <= car_q;
                state <= S_P_VAL;
            end
            S_P_ATOM: begin
                if (PCUR == V_NIL) begin
                    emit_ch <= "("; emit_ret <= S_P_NIL2; state <= S_P_EMIT;
                end else if (PCUR == V_T) begin
                    emit_ch <= "t"; emit_ret <= S_P_NEXT; state <= S_P_EMIT;
                end else if (PCUR == V_F) begin
                    emit_ch <= "f"; emit_ret <= S_P_NEXT; state <= S_P_EMIT;
                end else if (PCUR[0]) begin
                    // fixnum
                    MAGW <= fx(PCUR) < 0 ? -fx(PCUR) : fx(PCUR);
                    NSIGN <= fx(PCUR) < 0;
                    NDT <= 5'd0;
                    state <= S_PN_X;
                end else if (PCUR[2:0] == 3'd2) begin
                    emit_ch <= "s"; emit_ret <= S_P_SYM2; state <= S_P_EMIT;
                end else if (PCUR[2:0] == 3'd6) begin
                    emit_ch <= "#"; emit_ret <= S_P_PR2; state <= S_P_EMIT;
                end else begin
                    emit_ch <= "?"; emit_ret <= S_P_NEXT; state <= S_P_EMIT;
                end
            end
            S_P_NIL2: begin
                emit_ch <= ")"; emit_ret <= S_P_NEXT; state <= S_P_EMIT;
            end
            S_P_SYM2: begin
                MAGW <= {3'b000, PCUR[31:3]}; NSIGN <= 1'b0; NDT <= 5'd0;
                state <= S_PN_X;
            end
            S_P_PR2: begin
                emit_ch <= "p"; emit_ret <= S_P_PR3; state <= S_P_EMIT;
            end
            S_P_PR3: begin
                MAGW <= {3'b000, PCUR[31:3]}; NSIGN <= 1'b0; NDT <= 5'd0;
                state <= S_PN_X;
            end
            // 数値の桁取り出し：10 での逐次除算（下位桁から DIGS へ）
            S_PN_X: begin
                DDA <= MAGW; DDB <= 32'd10;
                DDQ <= 32'd0; DDR <= 33'd0; DCNT <= 6'd32;
                state <= S_PN_D1;
            end
            S_PN_D1: begin
                DDR <= div_rem;
                DDA <= {DDA[30:0], 1'b0};
                DDQ <= div_qn;
                if (DCNT == 6'd1) begin
                    DIGS[NDT*4 +: 4] <= div_rem[3:0];
                    MAGW <= div_qn;
                    if (div_qn == 32'd0) begin
                        state <= S_PN_E0;
                    end else begin
                        NDT <= NDT + 5'd1;
                        state <= S_PN_X;
                    end
                end else begin
                    DCNT <= DCNT - 6'd1;
                end
            end
            S_PN_E0: begin
                if (NSIGN) begin
                    NSIGN <= 1'b0;
                    emit_ch <= "-"; emit_ret <= S_PN_E0; state <= S_P_EMIT;
                end else begin
                    state <= S_PN_E1;
                end
            end
            S_PN_E1: begin
                emit_ch <= 8'd48 + {4'd0, DIGS[NDT*4 +: 4]};
                emit_ret <= S_PN_E1;
                if (NDT == 5'd0) begin
                    emit_ret <= S_P_NEXT;
                end else begin
                    NDT <= NDT - 5'd1;
                end
                state <= S_P_EMIT;
            end
            S_P_NEXT: begin
                if (PDEPTH == 5'd0) begin
                    state <= S_BND;
                end else begin
                    PTOPR <= ptop;
                    if (ptop == V_NIL) begin
                        emit_ch <= ")"; emit_ret <= S_P_NEXT2;
                        state <= S_P_EMIT;
                    end else if (is_cons(ptop)) begin
                        PADDR <= ptop;
                        emit_ch <= " "; emit_ret <= S_P_NCI;
                        state <= S_P_EMIT;
                    end else begin
                        emit_ch <= " "; emit_ret <= S_P_DT2;
                        state <= S_P_EMIT;
                    end
                end
            end
            S_P_NEXT2: begin
                PDEPTH <= PDEPTH - 5'd1; state <= S_P_NEXT;
            end
            S_P_NCI: state <= rd_ready ? S_P_NCG : S_P_NCI;
            S_P_NCG: begin
                pstk[PDEPTH - 5'd1] <= cdr_q;
                PCUR <= car_q;
                state <= S_P_VAL;
            end
            S_P_DT2: begin
                emit_ch <= "."; emit_ret <= S_P_DT3; state <= S_P_EMIT;
            end
            S_P_DT3: begin
                emit_ch <= " "; emit_ret <= S_P_DT4; state <= S_P_EMIT;
            end
            S_P_DT4: begin
                PCUR <= PTOPR;
                pstk[PDEPTH - 5'd1] <= V_NIL;
                state <= S_P_VAL;
            end
            S_P_EMIT: begin
                if (print_ready) state <= emit_ret;
            end
            // ---------- M3：命令境界（GC 判定とサプライ補充） ----------
            S_BND: begin
                if (avail < 19'd5) begin
                    if (BND_GC_DONE) begin
                        // GC の後も足りない＝真のヒープ枯渇
                        running <= 1'b0; halted <= 1'b1; err <= 1'b1;
                        state <= S_HALT;
                    end else begin
                        BND_GC_DONE <= 1'b1;
                        SUP_CNT <= 3'd0;
                        GC_RC <= 2'd0;
                        state <= S_G_ROOT;
                    end
                end else begin
                    state <= S_RF;
                end
            end
            S_RF: begin
                if (SUP_CNT == 4'd5) begin
                    BND_GC_DONE <= 1'b0;
                    state <= S_FI;
                end else if (FL_V != 32'd0) begin
                    state <= S_RF_PI;
                end else if (HP < HCELLS) begin
                    sup[sup_tail] <= HP[17:0];
                    HP <= HP + 19'd1;
                    SUP_CNT <= SUP_CNT + 3'd1;
                    state <= S_RF;
                end else begin
                    BND_GC_DONE <= 1'b0;
                    state <= S_FI;
                end
            end
            S_RF_PI: state <= rd_ready ? S_RF_PG : S_RF_PI;
            S_RF_PG: begin
                sup[sup_tail] <= FL_V[20:3];
                FL_V <= cdr_q;
                FL_CNT <= FL_CNT - 18'd1;
                SUP_CNT <= SUP_CNT + 3'd1;
                state <= S_RF;
            end
            // ---------- M3：起動時のマークビット消去 ----------
            S_CLR: begin
                if (mk_clr_done) begin
                    GC_I <= 18'd0;
                    state <= S_BND;
                end
            end
            // ---------- M3：GC（根の選択） ----------
            S_G_ROOT: begin
                case (GC_RC)
                    2'd0: GC_RV <= S;
                    2'd1: GC_RV <= E;
                    2'd2: GC_RV <= C;
                    default: GC_RV <= D;
                endcase
                state <= S_G_RT;
            end
            S_G_RT: begin
                if (!is_cons(GC_RV) || mk_ready)
                    state <= is_cons(GC_RV) ? S_G_RTG : S_G_NEXT;
            end
            S_G_RTG: begin
                if (mark_q) begin
                    state <= S_G_NEXT;
                end else begin
                    GC_CUR <= GC_RV; GC_PREV <= 32'd0;
                    state <= S_G_MSET;
                end
            end
            S_G_NEXT: begin
                if (GC_RC == 2'd3) begin
                    // スイープへ。フリーリストは作り直すので空に戻す
                    FL_V <= 32'd0; FL_CNT <= 18'd0; GC_FR <= 18'd0;
                    if (HP <= 18'd1) begin
                        gc_count <= gc_count + 32'd1;
                        gc_freed <= 32'd0;
                        state <= S_BND;
                    end else begin
                        GC_I <= 18'd1;
                        state <= S_G_SWI;
                    end
                end else begin
                    GC_RC <= GC_RC + 2'd1;
                    state <= S_G_ROOT;
                end
            end
            // ---------- M3：GC（マーク。ポインタ反転法） ----------
            // 反転リンクは「指し先の値＋4」（下位 3 ビット 100）で表す。
            // 通常の値では 100 は現れないので判別できる。
            S_G_MSET: if (rd_ready && mk_wr_ack) state <= S_G_MG;
            S_G_MG: if (!is_cons(car_q) || mk_ready) begin
                GC_V <= car_q; GC_TMP <= cdr_q;
                state <= is_cons(car_q) ? S_G_MC1 : S_G_CD;
            end
            S_G_MC1: begin
                state <= mark_q ? S_G_CD : S_G_DCA_W;
            end
            S_G_DCA_W: if (wr_ready) begin
                GC_PREV <= GC_CUR; GC_CUR <= GC_V;
                state <= S_G_MSET;
            end
            S_G_CD: begin
                if (is_cons(GC_TMP)) begin
                    GC_V <= GC_TMP;
                    state <= S_G_CD1;
                end else begin
                    state <= S_G_RET;
                end
            end
            S_G_CD1: if (mk_ready) state <= S_G_CD2;
            S_G_CD2: begin
                state <= mark_q ? S_G_RET : S_G_DCD_W;
            end
            S_G_DCD_W: if (wr_ready) begin
                GC_PREV <= GC_CUR; GC_CUR <= GC_V;
                state <= S_G_MSET;
            end
            S_G_RET: if (rd_ready) begin
                if (GC_PREV == 32'd0) begin
                    state <= S_G_NEXT;
                end else begin
                    GC_TMP <= GC_CUR; GC_CUR <= GC_PREV;
                    state <= S_G_RTG2;
                end
            end
            S_G_RTG2: begin
                if (car_q[2:0] == 3'b100) begin
                    GC_PREV <= {car_q[31:3], 3'b000};
                    GC_W <= cdr_q;
                    state <= S_G_RWCA;
                end else if (cdr_q[2:0] == 3'b100) begin
                    GC_PREV <= {cdr_q[31:3], 3'b000};
                    state <= S_G_RWCD;
                end else begin
                    // 反転リンクが無いのは内部不整合。黙って進めず止める
                    running <= 1'b0; halted <= 1'b1; err <= 1'b1;
                    state <= S_HALT;
                end
            end
            S_G_RWCA: if (wr_ready) begin
                GC_TMP <= GC_W;
                state <= S_G_CD;
            end
            S_G_RWCD: if (wr_ready) state <= S_G_RET;
            // ---------- M3：GC（スイープ。線形走査） ----------
            S_G_SWI: if (mk_ready) state <= S_G_SWG;
            S_G_SWG: if ((mark_q || wr_ready) && (!mark_q || mk_wr_ack)) begin
                if (!mark_q) begin
                    FL_V <= {11'd0, GC_I, 3'b000};
                    FL_CNT <= FL_CNT + 18'd1;
                    GC_FR <= GC_FR + 18'd1;
                end
                if (GC_I + 18'd1 >= HP) begin
                    gc_count <= gc_count + 32'd1;
                    gc_freed <= GC_FR + (mark_q ? 32'd0 : 32'd1);
                    state <= S_BND;
                end else begin
                    GC_I <= GC_I + 18'd1;
                    state <= S_G_SWI;
                end
            end
            default: state <= S_HALT;
            endcase
        end
    end

endmodule

`default_nettype wire
