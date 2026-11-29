# SECD ネイティブ Lisp マシン — M1＋M2＋M3＋M4＋M5

設計の権威は `../LISP-CPU-DESIGN.md` と `../LISP-CPU-SECD.md`、
意味論のゴールデンは `../secd_sim.py`。M1 は遷移エンジンと
UART イメージロード、M2 は SD カードからの起動、M3 は GC
（mark-sweep の回路化）、M5 は call/cc（CC 命令）と
dynamic-wind（ライブラリ層）。M4 は SDRAM 裏付けの
ページングヒープ（論理 2MB、`../LISP-CPU-PAGING.md`）。

## ファイル

| ファイル | 役割 |
|---|---|
| `secd_cpu.v` | SECD 遷移エンジン本体（S/E/C/D＋作業レジスタ、fetch→decode→execute の FSM、遷移カウンタ、PRINT プリンタ内蔵、M3 で GC とサプライ式アロケータ、M5 で CC 命令と継続 invoke、set-car! を追加）。M4 でヒープアクセスは全て `secd_pager` 経由の論理アドレス（18 ビット）に |
| `secd_pager.v` | M4 のページング層。ページテーブル（4,096×32bit）＋128 フレームの BSRAM キャッシュ＋8 エントリ TLB＋CLOCK 置換。フォルトはエンジンのストールとして解決し、SDRAM へフィル／書き戻し。GC 用マークビット（SDRAM 予約領域）の専用エンジンと、TLHS ロード用の無フィル割り当て経路も持つ |
| `sdram_ctrl.v` | SDRAM コントローラ（`../hw-tests/sdram/` の実機検証済み版を複写。50MHz、CAS 3、自動リフレッシュ、64MB 全域） |
| `sdram_model.v` | Verilator 用 SDRAM ピンレベルモデル（`../hw-tests/sdram/` から複写、プロトコル検査付き）。`tb_top.v` 経由で SoC 検証に使う |
| `tb_top.v` | 検証用ラッパ。SoC トップ（dut）＋SDRAM ピンモデルを 1 モジュールに束ねる |
| `build_soc.sh` / `secd.cst` | M4 の合成レシピ（デュアルパーパスピン解放フラグ付き）とピン制約（tang_sd.cst＋SDRAM ピンの統合） |
| `uart.v` | 115200 8N1 UART（`../lisp-sd/soc.v` の UART 部を部品化） |
| `tlhs_sink.v` | TLHS イメージのバイト列→ヒープ書き込み（ヘッダ解釈＋ペイロード組立＋チェックサム）。M2 で部品化し、UART／SD の両経路で共用 |
| `sd_boot.v` | M2 の SD ブートローダ。SPI 初期化（CMD0/8/ACMD41/58）→FAT32 マウント→ルートの `SECDIMG.BIN` を FAT チェーンで辿ってシンクへ直通。セクタはバッファせずストリーム解釈 |
| `secd_top.v` | SoC トップ。リセット後はまず SD 起動を試し、失敗したら UART 転送待ちにフォールバック。実行→STOP で転送待ちへ。M4 で SDRAM ピンと統計行（STOP 後に `FAULTS <n> WB <n>` を UART 出力、`PRINT_STATS`）を追加 |
| `IMAGE.md` | イメージ形式 TLHS と値・命令の符号化 |
| `export_image.py` | sim のコンパイラで式→TLHS イメージ（.bin／.hex） |
| `golden.py` | sim からゴールデン値（結果・遷移数・PRINT）を生成 |
| `tb_main.cpp` / `run_tests.py` | CPU 単体の Verilator 検証（`RESULTS.md` の M1 表を出す）。M4 で tb_main にワードレベルの SDRAM モデル（C++）を内蔵 |
| `run_m4_tests.py` | M4 の検証。大規模テスト（10 万セルのリスト構築＋合計、生存 5 万セルを保ったまま総確保が論理ヒープを大きく超える GC ヘビー）を 128／16 フレーム両構成で回し、SoC トップの統計行も確認。実機用イメージ `build/m4_hw.bin` の生成もここ |
| `tb_soc.cpp` | トップの UART 越し end-to-end 検証（カードなし→フォールバック込み） |
| `tb_sd.cpp` / `run_m2_tests.py` | M2 の検証。SD カードの SPI バイトレベルモデル＋実カード形状の FAT32 イメージで起動とフォールバックを確認 |
| `run_gc_tests.py` | M3 の検証。総確保量がヒープを超えるプログラム群（golden.py の GC_TESTS）を GC カウンタ付きで確認。真の枯渇テスト（RTL のみ）も含む |
| `prelude.py` | M5 のライブラリ層。プログラムを letrec で包み、winders を持つ call-with-current-continuation と dynamic-wind を提供 |
| `run_cc_tests.py` | M5 の検証。raw call/cc（golden.py の CC_TESTS）と dynamic-wind（WIND_TESTS、PRINT トレースで順序確認） |
| `make_sd_image.py` | 実カードと同じ形状（LBA 2048／spc=16／fat_begin=5304／data_begin=34816）の FAT32 イメージ生成 |
| `tb_dbg.cpp` | sd_boot の状態遷移トレース用（デバッグ道具） |
| `soc.fs` / `soc.bin` | 合成済みビットストリーム（SRAM 用。git 管理外） |

## 検証

```
python3 run_tests.py     # M1：11 テスト＋PRINT スモーク
python3 run_m2_tests.py  # M2：SD 起動とフォールバック＋複合順序 6 ケース
python3 run_gc_tests.py  # M3：GC テスト 4 件＋枯渇テスト 1 件
python3 run_cc_tests.py  # M5：call/cc 6 件＋dynamic-wind 4 件
python3 run_m4_tests.py  # M4：大規模 2 件×2 構成＋SoC 統計行（長時間）
```

M1 の合格条件（設計書の検証計画 1・2）：全テストで ①最終 S の
先頭値 ②PRINT 出力 ③遷移カウンタ（STOP 込み）が sim と一致
すること。**全 12 件一致**（詳細は `RESULTS.md`）。PRINT の
形の追加確認（リスト、ドット対、nil、負数、入れ子、大きな数、
0）も全一致。M1 は実機確認も済み（SRAM 書き込みで fib 10
→ "55"、RESULTS.md の実機確認の節）。

M2 の合格条件：**全 4 ケース一致**（RESULTS.md の M2 の節）。

- A SD 起動：SECDIMG.BIN（fib 10＋PRINT）から起動し "55"、
  遷移数 2,879 がゴールデンと一致
- B ファイルなし → UART フォールバックで t12 が "42"
- C 破損イメージ（チェックサム不一致）→ 同上
- D カードなし → 同上（フォールバックまで 21,924,034
  サイクル ≒ 50MHz で 0.44 秒）

トップの UART end-to-end（`tb_soc.cpp`）も、正常イメージで
"42"、1 バイト壊したイメージで '!' を確認済み。

M3 の合格条件：**全 5 件一致**（RESULTS.md の M3 の節）。

- g01 ゴミを cons して捨てるループ（総確保 ~37k セル）：
  結果・遷移数が一致し、GC 4 回
- g02 深い非末尾再帰の各段でゴミを作る（総確保 ~78k セル）：
  一致し、GC 10 回。D の鎖が GC を跨いで正しく辿れている
- g03 churn の後で letrec の循環環境を使う：一致し、GC 3 回
- g04 1,000 セルの生存リストを GC を跨いで構築：一致し、GC 5 回
- g05 生存集合が育ち続けるプログラム（RTL のみ）：GC 21 回の
  後、真の枯渇で err ハルト（ハングしない）

M5 の合格条件：**全 10 件一致**（RESULTS.md の M5 の節）。

- c01 深い再帰からの脱出、c02 同じ継続を 3 回呼ぶ
  multi-shot、c03 別の動的文脈からの invoke、c04 末尾位置の
  call/cc、c05 継続が GC を跨いで生きる（GC 3 回）、
  c06 PRINT スモーク。いずれも結果・遷移数・PRINT が一致
- w01〜w04 dynamic-wind：通常フロー（入れ子）、脱出時の
  after、再突入時の before 再実行、入れ子からの脱出の
  after 順序を PRINT トレース（'13542'／'12'／'1212'／
  '1342'）で確認し、結果・遷移数も一致

M4 の合格条件：**全 5 件一致**（RESULTS.md の M4 の節）。
ページングが意味論的に不可視であること（M1／M2／M3／M5 の
全スイートが従来どおり一致）＋大規模テストでの新規確認。

- m4a 100,000 セルのリスト構築＋合計：128 フレーム／
  16 フレーム両構成で結果・遷移数がゴールデンと一致し、
  フォルト・書き戻しとも > 0、GC 15 回
- m4b 生存 ~50,000 セルを保持して大量確保（GC 23 回、
  枯渇なし）：両構成で一致
- top SoC トップ（SDRAM ピンモデル付き）で実機用イメージ
  （~50,000 セル＋PRINT）を UART 実行：TX が "50000" の
  後に統計行 `FAULTS <n> WB <n>`（両方 > 0）を含み、
  遷移数 1,450,034 がゴールデンと一致

なお GC／CC スイート（M3／M5）は、M3 当時のアロケータ
条件（8,192 セル）を再現するため、同一 RTL の
HCELLS=8192 構成で回している（大規模構成は M1＋M4 で
検証）。M2 スイートは統計行を切った構成（PRINT_STATS=0）
で従来の TX 形状のまま確認し、統計行そのものは M4 の
top テストで検証する。

## 合成

M4 からは `build_soc.sh`（secd.cst 使用）。**GW5A の
デュアルパーパスピン解放が必須**：付けないと B2
（SDRAM DQ12、D08/I2C-SDA 兼用）が常時 1 に張り付く。

```
./build_soc.sh
# 中身：
yosys -p 'read_verilog secd_cpu.v secd_pager.v uart.v tlhs_sink.v sd_boot.v sdram_ctrl.v secd_top.v; synth_gowin -top top -json build/soc/soc.json'
nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
  --vopt cst=secd.cst --vopt i2c_as_gpio --vopt sspi_as_gpio \
  --json build/soc/soc.json --write build/soc/soc_pnr.json --freq 50
gowin_pack -d GW5A-25A --cpu_as_gpio --mspi_as_gpio --sspi_as_gpio \
  --i2c_as_gpio --ready_as_gpio --done_as_gpio --reconfign_as_gpio \
  -o build/soc/soc.fs build/soc/soc_pnr.json   # --jtag_as_gpio は付けない
python3 ../fs2bin.py build/soc/soc.fs   # ../top.bin に出るので soc.bin へ移す
```

結果（2026-11-29、M4）：

- LUT4 14,987/23,040（65%）、DFF 5,078（22%）
- **BSRAM 37/56（66%）** — 128 フレームのキャッシュ＋
  ページテーブルが収まり、設計書の標準 128 フレームで出荷
- **最大周波数 52.78MHz**（配線後、目標 50MHz で PASS）
- soc.bin 868,464 バイト（MD5 `f1840c6677cee9b21d365a22309adf7c`）、
  soc.fs MD5 `57f07e66842bc26d9f6c3dab6ef7dea8`

結果（2026-11-29、M5）：

- LUT4 8,024/23,040（34%）、DFF 3,511（15%）
- **BSRAM 33/56（58%）** — car／cdr 各 8,192×32 のヒープ分に、
  GC のマークビット RAM（8,192×1）が +1 ブロック
- **最大周波数 86.37MHz**（配線後、目標 50MHz で PASS）
- soc.bin 855,144 バイト（MD5 `f173ffc65cb0b1b28cd4c200e45be1f3`）、
  soc.fs MD5 `45b146d16cfec695f0798563bce6e8b4`

（M3 実機デバッグ修正後：LUT4 7,750、DFF 3,437、BSRAM 33/56、
85.08MHz、soc.bin MD5 `95c3525551a0ef79e5dba768bb65a8af`）

（M3 当初：LUT4 7,703、DFF 3,436、BSRAM 33/56、70.13MHz、
soc.bin MD5 `6bcec039680852fdc0c7b42872f97db7`）

（M2 の結果：LUT4 6,645、DFF 3,123、BSRAM 32/56、64.68MHz、
soc.bin MD5 `989691d587213397c0ad7e7eae533817`）

## 実装上の判断と注意

- **乗算・除算は逐次演算**。組み合わせ回路の 32×32 乗算と
  32 ビット除算では 6.91MHz まで落ちたため、PRIM の MUL は
  shift-add 32 回、DIV と PRINT の 10 進変換は共用の逐次除算
  32 回に置き換えた（遷移数は不変、サイクルだけ増える）。
- **MULT36X36 は使わない**。yosys が推論した MULT36X36 は
  GW5A-25 では配置できなかった（実機の DSP は 12×12／27×18 系）。
- **SD ブートでも乗算を使わない**。クラスタ→LBA の乗算は、
  FAT の spc が常に 2 の冪であることを使ってシフトに置換
  （2 の冪でない spc は弾く）。nfats×fatsz は累算で求める。
  32×8 の乗算をそのまま書くと MULT18X18 に推論されて
  配置できなかった。
- **PRINT スタックはレジスタ実装**（`(* mem2reg *)`）。GW5A
  Version A には分散 RAM が無く、RAM16SDP4 は配置できない
  （TangLisp のレジスタファイルと同じ罠）。
- DIV の意味論：ハードは 0 方向への切捨て、sim は床除算。
  負の被除数でのみ差が出る（テスト範囲外）。0 除算は 0。
- ATOM は「cons でないこと」。sim ではクロージャが tuple の
  ため atom? が真になるが、ハードではクロージャも cons なので
  偽になる（テスト範囲外。M1 では値としてのクロージャを
  atom? にかけるプログラムは対象外とする）。
- **確保は「サプライ」方式**（M3）。命令境界でフリーリスト→
  バンプの順に最大 5 セル（1 命令の最大確保数。M3 までは
  AP の 4、M5 で CC の 5 に拡張）を補充しておき、各命令は
  サプライから消費する。命令が終わるたびに残量（サプライ＋
  フリーリスト＋バンプ残）を数え、5 未満なら GC を回して
  から次命令へ進む。この規律で GC の根は S/E/C/D の 4 つ
  だけで足り、作業レジスタ T0〜T3 を根に数えなくてよい。
  なお閾値変更で GC の発動回数はわずかに変わる（g05 は
  20 回→21 回）。遷移数には影響しない。
- **call/cc（M5）は CC 命令＋AP／TAP 内 invoke**。
  `(call/cc f)` は `LDC NIL; (CC . 継続コード); CONS; f;
  AP/TAP` とコンパイルする。継続コードはフォームの継続
  そのもので、コンパイラが静的に知っているため、CC は
  f の評価前に走っても正確なスナップショットを捕れる。
  継続値は `(MARK . (S . (E . (C . D))))` の cons 鎖で、
  MARK＝(255<<3)|6 はソースのデータから作れない prim
  タグ値。AP／TAP は関数セルの car が MARK なら継続と
  判別する（クロージャの car はコードポインタ）。invoke
  は引数リストの先頭を値として S／E／C／D を復元する
  （引数なしは nil、余分な引数は無視。Scheme のエラー
  仕様とは異なる寛容な定義）。CC は 1 遷移、invoke は
  AP／TAP の 1 遷移として数え、sim と定義を一致させた。
- **set-car!（M5）** は dynamic-wind 専用機構ではなく、
  対の car を書き換える汎用プリミティブ（R7RS base の
  set-car!）。言語に set! が無いため、ライブラリ層が
  可変状態（箱）を持つにはこれが要る。dynamic-wind の
  winders は prelude.py の箱に入り、機械側に winders の
  仕組みは無い。
- **dynamic-wind（M5）はライブラリ層だけ**。prelude.py が
  プログラムを letrec で包み、`call-with-current-continuation`
  （winders を持つラッパ。raw の call/cc は特殊形式で名前が
  塞がっているため正式名の方）と `dynamic-wind` を提供
  する。古典的な方式：捕獲時に winders を記録し、invoke
  時に共通末尾まで after を畳み、そこから before を開く。
  フレームには単調増加の serial を付け、sim の構造等値な
  `=` とハードのポインタ等値な `=` で共通末尾の探索結果が
  ずれないようにした。プリルード内で raw call/cc を直接
  使うと winders は追随しない（raw の契約）。
- **GC（M3）**：マークはポインタ反転法（Deutsch–Schorr–
  Waite）。反転リンクはポインタの下位 3 ビットにタグ `100`
  を付けた形で表す（通常値では現れない）。マークビットは
  専用の 8,192×1 RAM。スイープは [1, HP) の線形走査で
  フリーリストを組み直す。GC は遷移カウンタを進めない。
  実行回数と最終回の回収セル数は CPU の `gc_count` /
  `gc_freed` 出力で観測できる（tb_main が表示）。GC 後も
  足りなければ真の枯渇として err ハルト。開始時にマーク
  ビットを全消去する（約 8k サイクル、実行ごとに 1 回）。
  サプライ配列も `(* mem2reg *)` が要る（PRINT スタックと
  同じ Version A の罠）。
- SD ブートの簡略化：exFAT の OEM 名チェックは省略した
  （BPB の妥当性検査で実質弾かれる）。FAT エントリがセクタ
  境界をまたぐ場合（オフセット 509〜511）にも対応済み。
- RESULTS.md の運用：`run_tests.py` が M1 表を再生成し、
  実機確認・M2 の節は保持する。`run_m2_tests.py` は M2 の
  節を、`run_gc_tests.py` は M3 の節を、`run_cc_tests.py`
  は M5 の節を差し替える。実行順は run_tests.py →
  run_m2_tests.py → run_gc_tests.py → run_cc_tests.py。
- M3 の実機確認は RESULTS.md の「M3 実機確認」の節のとおり
  済み。M5 の実機確認はまだ（ビットストリームまで）。
