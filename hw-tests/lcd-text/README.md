# LCD TEXT — ILI9341 文字グリッド描画 (SCREEN-PROTOCOL 受信機)

Tang Primer 25K + Muse Lab PMOD-TFTLCD (ILI9341) に、40 桁 × 15 行の
文字グリッドを表示する Verilog 設計。UART (115200 8N1) で
[SCREEN-PROTOCOL v1](../../SCREEN-PROTOCOL.md) のフレームを受け取り、
横長 320×240 で描く。起動直後はスプラッシュ (テストグリッド) を出す。

## F3 との関係

FIRMWARE.md の F3 (顔) のうち、**グリッド→パネルの転送エンジン**の
プロトタイプ。パネル初期化は実機実績のある [../lcd](../lcd) の
`ili9341.v` を土台にし、描画先を「8 色バー」から「外部が決める
ピクセル色」に差し替えた。F3 本体の計画 (熱い部分だけ C プリミティブ、
描画と UI は Lisp という分担) はそのままで、本設計はその受け側の
形と転送量・タイミングを先に固めるためのもの。

## 構成

| ファイル | 役割 |
|---|---|
| `lcd_text_top.v` | トップ。純 POR、グリッド RAM (文字/属性 600 セル)、スプラッシュローダ、色決定 |
| `ili9341_text.v` | パネル制御。初期化 ROM (実績列) + 連続リフレッシュ描画。ピクセル色はトップから受ける |
| `scr_parser.v` | SCREEN-PROTOCOL パーサ。`#SCR# 40 15` + 16進30行 + `#END#` を切り出し RAM へ書く。崩れたら次の `#SCR#` で再同期 |
| `uart.v` | 115200 8N1 UART (`../../secd/uart.v` の複写、DIV をパラメータ化) |
| `font_rom.v` | 8×8 フォント ROM (自動生成) |
| `splash_rom.v` | スプラッシュのグリッド (自動生成) |
| `gen_assets.py` | フォント/スプラッシュ/テストフレーム/ゴールデンの単一の真実源 |
| `tb_text.cpp` | Verilator テストベンチ |
| `frame.txt` | TB が送るテストフレーム (自動生成) |

- セル = 8×16 ピクセル。グリフは 8×8 フォントを縦 2 倍ドットで描く。
- パレット (RGB565): 前景 **0xFF9B** (warm off-white #FFF2D9)、
  背景 **0x10C5** (deep navy #10182E)。属性 bit0 (反転) のセルは
  前景/背景を入れ替える (実装は `font_bit XOR attr[0]` で色選択)。
- MADCTL は **0x28 (MV|BGR)**。実績版 (縦長) との差はこの 1 バイト
  だけで、CASET/RASET は 0..319 / 0..239 に広げた。
- 描画は連続リフレッシュ (1 フレーム ≈ 153,600B を 12.5MHz SPI で
  転送、約 100ms 周期)。フレーム受信直後は 1 回だけティアリングが
  見えることがある。
- グリッド RAM は同期読み BSRAM。ピクセル境界で色が 1 サイクル
  遅れる問題は、描画 FSM に待ちサイクル (ST_DPREP) を挟んで解いた。

## ピン配置 (Dock、2026-11-29 実機確定)

LCD は中段コネクタ **J5**: CS=A10, MOSI=E10, SCLK=K5, DC(RS)=K11。
UART: rx=B3, tx=C3。clk=E2 (50MHz)。リセットは純 POR のみ
(ボタン H11 は浮いて設計をリセットに張り付かせる実績があるため
使わない)。パネルの RESET はモジュール上 3V3 固定なので
ソフトリセット (0x01) を使う。バックライトは常時点灯。

## フォントの出自

**font8x8_basic** (Daniel Hepper、**Public Domain**。IBM の
パブリックドメイン VGA フォントを Marcel Sondaar が収集したものが
原典)。2026-11-30 に
https://github.com/dhepper/font8x8/blob/master/font8x8_basic.h
から U+0020〜U+007E を転記し、`gen_assets.py` 内の表を正とした。
バイト = グリフ行 (上が 0 行目)、ビット = 列で **LSB が左端**
('A' = {0C,1E,33,33,3F,33,33,00} がこの向きで A に読めることで確認)。

## 検証 (Verilator、`sh run_sim.sh`)

TB PASS (16,365,222 サイクル)。内訳:

1. 初期化バイト列が `../lcd/ili9341.v` の実績列と完全一致
   (意図的差分は MADCTL 0x08→0x28 のみ) — OK
2. スプラッシュの RAMWR ペイロード 153,600B が Python ゴールデン
   (`golden_splash.bin`) と完全一致 — OK
3. UART でテストフレーム (2,448B、反転セルと多種のグリフを含む)
   を送った後のクリーンな 1 フレームが Python ゴールデン
   (`golden_frame.bin`) と完全一致 — OK
4. 各描画の CASET (0..319) / RASET (0..239) ウィンドウ確認 — OK

## 合成 (`sh build.sh`)

OSS CAD Suite、GW5A-LV25MG121NC1 / family GW5A-25A:

- LUT4: 1,860 / 23,040 (8%)
- DFF: 305 / 23,040 (1%)
- BSRAM: 3 / 56 (5%)
- Fmax: 59.20 MHz (配線後、50MHz 動作に対して PASS)
- `lcd_text.bin`: 761,962 バイト、MD5 `e20c68b99cbf4bf91f81077584f3472a`

## 朝の実機確認手順

1. `lcd_text.bin` をいつもの JTAG SRAM 書き込みで流す
   (フラッシュには触らない)。
2. 数秒待つとスプラッシュが出るはず。写真を撮る:
   「Tang Primer 25K + PMOD-TFTLCD」のタイトル、英字・数字・
   記号の行、9 行目の「REVERSED:」が反転表示、が読めれば合格。
3. UART (115200 8N1、DTR on) から `frame.txt` の中身をそのまま
   送る。約 2.5KB、送信後に画面がテストグリッドに切り替わる。
   写真を撮る: 「TangLisp SCREEN-PROTOCOL test」、「REVERSED」
   だけ反転、最終行「--- end of test frame ---」が読めれば合格。
4. 向きの注意: MADCTL=0x28 で横長になる想定だが、実機で
   180° 回転や鏡像に見えたら MADCTL の MX/MY を足した値
   (0x68 / 0xA8 / 0xE8) が候補。`ili9341_text.v` の ROM 53 番地の
   データ 1 バイトだけの変更で済む。

## 実機確認（2026-11-30 朝、SRAM 書き込み、lcd_text.bin MD5 e20c68b9…）

- JTAG で書き込み（STATUS 0x70026020、DONE=1、CRC_ERR=0）。
- **スプラッシュ**：タイトル＋英字/数字/記号の行＋反転行
  （REVERSED:）＋「hidamari: fg #FFF2D9 on bg #10182E」が、
  横長・正しい向きで表示された（清涼の写真で確認）。
  MADCTL 0x28 の向きで正解だった。
- **テストフレーム**：frame.txt（2,448B）を UART から送ると
  全面が切り替わり、「TangLisp SCREEN-PROTOCOL test」から
  「--- end of test frame ---」まで全行が正しく描画され、
  「Normal / REVERSED sample」の REVERSED 部分は反転表示に
  なった（清涼の写真で確認）。
- これで SCREEN-PROTOCOL の受信→グリッド→パネル描画の
  一連が実機でも通った。**LCD 文字グリッド描画は実機合格**。
  フラッシュは未変更（電源を切れば TangLisp PROG43 に戻る）。
