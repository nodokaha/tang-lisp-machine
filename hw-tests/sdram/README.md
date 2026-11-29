# SDRAM 単体テスト (Tang Primer 25K + TANG_SDRAM モジュール)

Dock の 2×20 40pin ヘッダに挿した Sipeed TANG_SDRAM モジュール
(Winbond W9825G6KH-6 ×2 = 64MB) の読み書きを全アドレス空間で検証し、
結果をドック UART (115200 baud) に出すだけの単体デザイン。
TangLisp / SECD の M4 (SDRAM ヒープ) に先立つハードウェア確認用。

- 成果物: `sdram.bin` (SRAM ロード用、ビット反転形式。フラッシュ用ではない)
  - MD5: `abaab118cd5860627bc6ca6f11a78dac` / 741,958 bytes / IDCODE 0x0001281b
    （デュアルパーパスピン解放フラグ入りの合格ビルド。経緯は末尾の実機結果）
- 使い方: いつもの JTAG SRAM 書き込み (スマホ側 `~/top.bin` に置いて
  `run-jtag19.sh`) で流し込む。電源を切ればフラッシュの TangLisp に戻る。
  UART を開いておくと経過と判定が出る。判定行は約 2.7 秒ごとに
  繰り返し出力されるので、後から繋いでも見える。
- 所要時間: 全フェーズで約 30 秒。

## 期待される UART 出力

```
SDRAM TEST START
INIT DONE
WR 4MB
WR 8MB
...
RD 60MB
WALK AAAA/5555
BITS
SDRAM TEST PASS errors=0 bytes=67108864
```

失敗時:

```
SDRAM TEST FAIL errors=<n>
FIRST word=<word address> exp=<hex4> got=<hex4>
```

## ピン配置 (出典つき)

出典は 3 つ。**SDRAM の全 38 ボールについて [N] と [L] が完全一致**し、
モジュール側のヘッダ pin 番号とチップトポロジは [S] で裏取りした。

- [N] `nestang-25k/src/nestang.cst` (sipeed/TangPrimer-25K-example)
- [L] `sdram/src/sdram.cst` (ZiyangYE/LicheeTang25k_SDRAM, branch 133M)
  — このモジュール専用の SDRAM テスト兼コントローラで、133MHz で動作実績あり
- [S] 公式回路図 `Tang_sdram_xsds_V1.1_Schematic.pdf`
  (dl.sipeed.com の TANG/PMOD/TANG_SDRAM/ から取得。V1.2 回路図とも
  照合し、接続は同一だった)

| 信号 | FPGA ボール | ヘッダ pin [S] | 備考 |
|---|---|---|---|
| SDRAM_CLK | E3 | 20 | |
| SDRAM_CS (選択ビット) | K9 | 33 | 下記トポロジ参照 |
| RAS# | L10 | 32 | |
| CAS# | K10 | 31 | |
| WE# | J7 | 27 | |
| BA0 / BA1 | L9 / K8 | 34 / 35 | |
| A0..A12 | F6, F7, J10, J11, K7, H2, H1, H4, G4, J2, J8, J1, D1 | 37,38,39,40,28,25,26,23,24,21,36,22,19 | |
| DQM0 (LDM) / DQM1 (UDM) | L8 / L7 | 29 / 30 | |
| DQ0..DQ15 | K2, K1, L1, L2, K4, J4, G1, G2, E1, A1, F2, F1, B2, C2, L4, L3 | 1,2,3,4,5,6,7,8,18,17,16,15,14,13,10,9 | |
| clk 50MHz | E2 | — | lisp-sd/tang_sd.cst と同一 |
| uart_tx / uart_rx | C3 / B3 | — | 同上 |

### チップトポロジ [S] — ここが要点

- 2 つのチップは CLK / A / BA / DQ / DQM / RAS# / CAS# / WE# を全て共有。
  **CKE はモジュール上で +3.3V に固定** (FPGA には出ていない)。
- ヘッダ pin 33 の `SDRAM_CS0` は U1 の CS# に直結し、U2 の CS# には
  モジュール上の **74LVC1G04 インバータ**を通して入る。つまりこの
  1 本は通常のアクティブロー CS ではなく**チップ選択ビット**:
  `0` で U1 選択、`1` で U2 選択。非選択側のチップは全コマンドを
  deselect として受けるので、初期化・リフレッシュ・モード設定は
  **CS の両値でそれぞれ発行**する必要がある ([L] のコントローラも
  この方式で、初期化を 2 回回し、リフレッシュも両チップ分を打つ)。
- 電源は pin 11 (VIN) → モジュール上の LM1117-3.3 が生成。GND は pin 12。

アドレス配置 (16bit ワード単位、[L] と同じ):
`addr[24]` = チップ選択ビット、`addr[23:11]` = row (8192)、
`addr[10:9]` = bank (4)、`addr[8:0]` = column (512)。
2 チップ × 8192 × 4 × 512 × 2B = 64MB。

### 出典間の食い違い・注意点

- ピン配置そのものに食い違いは**なかった**。
- Wiki の回路図リンク (GitHub の `Tang_sdram_xsds_V1.1_Schematic`
  フォルダ) は現行リポジトリに存在せずリンク切れ。回路図は
  dl.sipeed.com から取得した (archived に V1.1、現行に V1.2/V1.3)。
- V1.1 回路図のチップシンボル名は MiSTer 由来の AS4C4M16SB-6TIN の
  ままになっているが、Sipeed のリリースノート (同梱 readme.txt) と
  V1.2 回路図で実装チップは W9825G6KH-6 ×2 と明記されている
  (ピン配置は互換)。
- [N] nestang のコントローラは CS を 0 に固定しアドレスも 23bit
  分しか使わない (8MB)。モジュールの片側しか使っていないだけで、
  ピン配置の矛盾ではない。本デザインは両チップ全域を使う。

## コントローラ (sdram_ctrl.v)

- クロック: 50MHz (基板クロックそのまま)。SDRAM へは反転クロックを
  出力し、チップはシステムクロックの立下がりでコマンドを取り込む
  (nestang と同じ方式)。読みデータは CL=3 の後、その立下がりで捕捉。
- 初期化 (チップごと): 200µs 待ち → PRECHARGE ALL → AUTO REFRESH ×4
  → MODE SET (BL=1, sequential, CAS 3, single write, 0x230)。
- アクセス: 1 ワード単位、オートプリチャージ付き。行を開きっぱなしに
  しないので、リフレッシュを任意のアクセス間に挿入できる。
- リフレッシュ: アイドル時に自動。384 サイクル (7.68µs) ごとに
  両チップへ AUTO REFRESH (要 8192 回 / 64ms = 7.8125µs 間隔)。
  UART 出力でテスト FSM が止まっている間も回り続ける。
- タイミング (50MHz = 20ns): tRCD 2cyc (40ns)、tRP 2cyc、
  tRFC 5cyc (100ns)、tMRD 2cyc — いずれも W9825G6KH-6 の最小値
  (tRCD/tRP ≈ 18ns、tRFC ≈ 66ns 級、tAC max 5ns) の 2 倍以上の余裕。

## テスト内容 (sdram_top.v)

| phase | パターン | 範囲 |
|---|---|---|
| 0 | `a[15:0] ^ a[23:8]` (アドレス由来) | 全 64MB |
| 1 | その反転 | 全 64MB |
| 2 | 0xAAAA | 各チップ先頭 2MB |
| 3 | 0x5555 | 同上 |
| 4 | `1 << a[3:0]` (歩行ビット) | 各チップ先頭 16 ワード |
| 5 | その反転 | 同上 |

書き込み→読み戻しで比較し、エラー数と最初のエラーを保持する。
4MB ごとに `WR/RD <n>MB` の進捗を出す。

## 検証 (シミュレーション)

`sim.sh` (iverilog) で、モジュールを模したビヘイビアモデル
(2 チップ、CS インバータ、CL つき読みパイプライン、プロトコル
違反チェックつき) に対して 2 本走らせ、両方合格:

1. 通常実行 (両チップの先頭/末尾セグメントに縮小):
   `SDRAM TEST PASS errors=0 bytes=65536`、モデル側プロトコル
   エラー 0、リフレッシュ発行 10,458 回を確認。
2. 故障注入 (chip0 の word 5 の読みデータを反転):
   `SDRAM TEST FAIL errors=6` / `FIRST word=5 exp=0005 got=fffa`
   を正確に検出 (10 進・16 進表示の経路もここで検証)。

モデルは電荷保持 (リフレッシュ抜けによるデータ化け) までは
模していない。実機での保持確認は本テスト自体が担う。

## 合成結果 (build.sh)

- LUT4 1884 / 23040 (8%)、DFF 699、IOB 25 + IOBUF 16、BSRAM 0
- Fmax 89.0MHz (clk ドメイン、nextpnr 推定) — 設計クロック 50MHz に対して余裕あり

## ファイル

- `sdram_top.v` — トップ + テスト FSM
- `sdram_ctrl.v` — SDRAM コントローラ (初期化/読み書き/リフレッシュ)
- `printer.v` — UART メッセージ出力 (10 進/16 進挿入つき)
- `uart.v` — secd/uart.v の再利用 (115200, DIV=434)
- `sdram.cst` — ピン制約 (出典コメントつき)
- `sdram_model.v` / `sim_top.v` / `tb_sdram.v` / `tb_sdram_fail.v` / `sim.sh` — 検証用
- `build.sh` — yosys → nextpnr → gowin_pack → fs2bin

## 実機結果（2026-11-29）：PASS ― 真因はデュアルパーパスピンの未解放

**最終結果：`SDRAM TEST PASS errors=0 bytes=67108864`（全フェーズ・64MB 全域）。**
合格ビルドの `sdram.bin` MD5 は `abaab118cd5860627bc6ca6f11a78dac`。

初回テストは FAIL（errors=35,651,616、FIRST word=0 exp=0000 got=1000）で、
切り分けは遠回りした。確定した事実と真因は以下の通り。

- 症状：**読み出しデータの bit12 だけが常時 1**。他 15 ビット・全アドレス・
  両チップ・初期化・リフレッシュは正常（scan2 の値マトリクス
  12 値×4 アドレス＋8K ワードパターンで確認）。
- アドレスエイリアシングは scan で否定。DQ12↔DQ13 のボール入替では
  不良が物理ネット側へ移動して見えたため、一時は「B2↔DQ12 ネットの
  ハードウェア不良」と結論した（**この結論は誤りだった**。下記参照）。
- **真因：DQ12 のボール B2 は GW5A のデュアルパーパスピン
  （IOB4A/D08、兼 I2C コンフィグポートの SDA）**。ビットストリームが
  コンフィグ用ピンをユーザ IO として解放していないと、このピンは
  コンフィグ側に掴まれたままプルアップで 1 を返し続ける
  （I2C の SDA がアイドル High なのと同型の症状）。
  Gowin 公式 IDE では「Dual Purpose Pin で JTAG 以外全部チェック」
  が作法（FPGA マガジンの作例解説等）だが、OSS フローでは既定で未解放。
- **対策（全ビルドスクリプトに適用済み）**：
  nextpnr に `--vopt i2c_as_gpio --vopt sspi_as_gpio`、
  gowin_pack に `--cpu_as_gpio --mspi_as_gpio --sspi_as_gpio
  --i2c_as_gpio --ready_as_gpio --done_as_gpio --reconfign_as_gpio`
  （`--jtag_as_gpio` だけは付けない＝書き込み経路を守る）。
  i2c/sspi は nextpnr 側 vopt と pack 側フラグを揃えないと
  gowin_pack が conflicting settings で落ちる。
  この状態で scan2 は PERR 0、本テストは全域 PASS になった。
- 教訓2つ：①デュアルパーパスピン（D08/SDA=B2 のほか D09=C2 等）は
  「動くピンと動かないピンが混ざる」形で現れる。C2（D09）は既定で
  たまたま解放側だった。②切り分け中の JTAG ロード／UART リスナ競合で
  観測が化けた（入替実験の初回など）。実験ビルドはバナー文字列で
  識別し、スマホ側プロセスを全部落としてから聞くこと。

診断用ファイル：`scan_top.v`/`printer_scan.v`/`build_scan.sh`
（アドレスエイリアシング検査）、`scan2_top.v`/`printer_scan2.v`/
`build_scan2.sh`（値マトリクス＋先頭 8K ワードのパターン検査）。
