# Tang Primer 25K で作る LISP マシン

Tang Primer 25K（FPGA ボード）で動く Lisp マシンのコード一式。自作 JTAG ドライバ、PicoRV32 ソフトコア SoC、小さい Lisp インタプリタ「TangLisp」、Lisp の評価そのものを回路にした専用マシン「SECD マシン」を含む。

使うには Tang Primer 25K と Dock、書き込みとコンソール用の Android スマホ（Termux）が要る。まず第1回の記事と `lisp-sd/README.md`（TangLisp のビルドと仕様）を読む。SECD マシンを触る場合は `secd/RESULTS.md` と `LISP-CPU-*.md` を読む。

- ボード：Tang Primer 25K（Gowin GW5A-LV25MG121、Device Version A）＋ Dock
- 開発マシン：Android スマホの Termux（書き込み・コンソールも全部スマホ）
- 追加モジュール：PmodMicroSD、TANG_SDRAM（W9825G6KH-6 ×2＝64MB）、PMOD-TFTLCD（ILI9341）

## 連載（Qiita）

- 第1回：[スマホだけで FPGA に Lisp マシンを作った話](https://qiita.com/nodokaha/items/54e0f4032e887c0f95dd)（原稿：`articles/01-tang-lisp.md`）
- 第2回：[FPGA の Lisp マシンが SD カードから起動するようになった話](https://qiita.com/nodokaha/items/bd831f225b961f7ebf6b)（原稿：`articles/02-tang-lisp-sd.md`）
- 第3回：[FPGA の Lisp マシンが電源だけで起動するようになった話](https://qiita.com/nodokaha/items/c54689997210ffb697cf)（原稿：`articles/03-tang-lisp-flash.md`）
- 第4回：[FPGA の Lisp マシンに、スマホからプログラムを送れるようになった話](https://qiita.com/nodokaha/items/9f78afd7ae9f59d139b2)（原稿：`articles/04-tang-lisp-app.md`）
- 第5回：[FPGA の中に、Lisp を評価する回路そのものを作った話](https://qiita.com/nodokaha/items/bbcfd814a3a4c2e8536a)（原稿：`articles/05-tang-lisp-secd.md`）

## 構成

- `lisp/` — 初代 SoC とファームウェア
  - `soc.v`：PicoRV32＋32KB RAM＋UART の最小 SoC
  - `regs_ff.v`：Version A（分散 RAM なし）向けの FF 版レジスタファイル
  - `lisp.c`：TangLisp v2 本体（reader／eval／クロージャ／mark-sweep GC／`set!`／末尾再帰最適化）
  - `fw_echo.c`：胚（エコーファーム）、`crt0.S`、`link.ld`、`tang_lisp.cst`
  - `picorv32.v`：YosysHQ/picorv32（ISC License）
- `lisp-sd/` — TangLisp の現行ファーム（SD 統合版）。SD／FAT32 から起動し、`AUTOEXEC.LSP` の自動実行、ヒープイメージ（世界）の保存／復元と名前付き世界、起動ランチャ、Lisp で書いた SD ドライバとシステムライブラリ `SYS.LSP`、画面 API `SCR.LSP` まで実装済み。PROG44 ではヒープ配置をリンカで固定し、世界ファイルにレイアウト指紋を持たせて配置ずれを自動で弾くようにした。ビルド手順と仕様の正本は `lisp-sd/README.md`
  - `card/` — SD カードへ置く Lisp ファイル群（`SYS.LSP`、`SCR.LSP`、転送用 `XFER-*.LSP` ほか）
- `secd/` — SECD ネイティブ Lisp マシン（Verilog）。遷移エンジン＋SD 単体起動＋GC の回路化＋call/cc／dynamic-wind＋SDRAM ページング（論理ヒープ 2MB）の M1〜M5 が実機合格済み。結果は `secd/RESULTS.md`、意味論のゴールデンは `secd_sim.py`、設計の正本は `LISP-CPU-*.md`
- `phone/` — スマホ Termux 側のツール群
  - `jtag*.py`：自作 JTAG ドライバ（BL616 の癖対策入り、SRAM 書き込み／フラッシュ焼き）
  - `uart_listen2.py`：UART 生死判定（DTR が要点）
  - `lisp.py`：ワンショット送信（send.txt 方式）、`lisp_test.py`：テスト群
  - `lisp_repl.py`：対話 REPL（termux-usb 直結版）
  - `lisp_server.py`／`lisp_client.py`：サーバー／クライアント分離版 REPL（出力をリアルタイムに流すための本命）
  - `run-*.sh`：termux-usb 用ラッパー
- `android-app/` — TangLisp 相棒アプリ（USB シリアル経由でプログラム送信、画面フレーム受信表示、キーボード直接入力、ツールランチャ）
- `hw-tests/` — 部品単体の実機テスト（SDRAM 全域テスト、LCD 点灯・文字グリッド描画）
- `top.v`〜`top5.v`、`tang*.cst` — LED 点灯確認と UART ストリーマの小さい設計
- `fs2bin.py` — `.fs` → バイナリ変換（SRAM 書き込み用：コメント行除去＋全バイト bit 反転）
- `fs2flash.py` — `.fs` → フラッシュ焼き用イメージ変換（生パッキング、反転なし）
- `LISP-MACHINE.md` — TangLisp 側の設計検討メモ
- `FIRMWARE.md` — ガジェット化（Flipper 風 PMOD 差し替え機）の設計メモ
- `LISP-CPU-*.md` — SECD マシンの設計メモ群（仕様・ページング・型・所有権・継続性・保証）
- `SCREEN-PROTOCOL.md` — 画面フレームプロトコル（40×15 文字グリッド）
- `articles/` — Qiita 原稿の置き場
- `rp2040/` — MacroPad RP2040 への移植検討メモ（`rp2040/DETOUR.md` 参照）

## TangLisp の仕様（要約）

- 値のタグ付けは SECD マシンと互換（31bit fixnum 即値、nil＝空リストで唯一の偽、cons、シンボル、クロージャ）
- 特殊形式：`quote` `if` `lambda` `define`（関数糖衣・自己再帰可）`let` `begin` `set!`。末尾再帰最適化あり
- SD 上の世界（ヒープイメージ）を保存／復元でき、電源を入れるだけで保存した世界から再開できる。世界ファイルにはレイアウト指紋が入り、ファーム側の配置と合わない世界は復元を拒否する（PROG44）
- 数値などの仕様は `lisp-sd/README.md` を正本とする

## ビルドと書き込み（概要）

- ツールチェーン：OSS CAD Suite（yosys `synth_gowin` → nextpnr-himbaechel `--device GW5A-LV25MG121NC1 --vopt family=GW5A-25A` → gowin_pack）。**デュアルパーパスピンの解放フラグが必須**：nextpnr に `--vopt i2c_as_gpio --vopt sspi_as_gpio`、gowin_pack に `--cpu_as_gpio --mspi_as_gpio --sspi_as_gpio --i2c_as_gpio --ready_as_gpio --done_as_gpio --reconfign_as_gpio`（`--jtag_as_gpio` は書き込み経路が死ぬので付けない）。片方だけだと SDRAM の DQ12（ボール B2、I2C の SDA 兼用）が常時 1 を読む
- ファームは RISC-V gcc（`-march=rv32i -mabi=ilp32 -fno-builtin`）
- 書き込みは 2 経路：SRAM 書き込み（電源を入れ直すと戻る、実験用）と、コンフィグフラッシュ焼き（TangLisp の常用形。電源だけで起動する）
- デバッガ（BL616）の癖 3 点（入力経路の固着→USB リセット、IR の 1 ビットずれ→命令を <<1、UART は DTR を立てないと流れない）は第1回の記事に詳しい

## ライセンス

- `lisp/picorv32.v` は YosysHQ/picorv32 の配布物（ISC License、Copyright Claire Xenia Wolf）
- それ以外は未設定（必要になったら決める）
