#!/bin/sh
# build_soc.sh — SECD SoC の標準合成レシピ（M4）。
# yosys → nextpnr-himbaechel → gowin_pack → fs2bin で
# SRAM 形式の soc.bin を作る。
#
# 必須（2026-11-29 の実機教訓）：GW5A のデュアルパーパスピンを
# 解放しないと B2（= SDRAM DQ12、D08/I2C-SDA 兼用）が常時 1 に
# 張り付く。nextpnr の vopt と gowin_pack のフラグは両方要る。
# --jtag_as_gpio は絶対に付けない（書き込み経路が死ぬ）。
set -e
cd "$(dirname "$0")"
OSS=${OSS:-$HOME/workspace/oss-cad/oss-cad-suite/bin}
export PATH="$OSS:$PATH"
mkdir -p build/soc

yosys -p 'read_verilog secd_cpu.v secd_pager.v uart.v tlhs_sink.v sd_boot.v sd_spi.v sdram_ctrl.v secd_top.v; synth_gowin -top top -json build/soc/soc.json'
nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
  --vopt cst=secd.cst \
  --vopt i2c_as_gpio --vopt sspi_as_gpio \
  ${SEED:+--seed $SEED} \
  --json build/soc/soc.json --write build/soc/soc_pnr.json --freq 50
gowin_pack -d GW5A-25A \
  --cpu_as_gpio --mspi_as_gpio --sspi_as_gpio --i2c_as_gpio \
  --ready_as_gpio --done_as_gpio --reconfign_as_gpio \
  -o build/soc/soc.fs build/soc/soc_pnr.json
python3 ../fs2bin.py build/soc/soc.fs
mv ../top.bin soc.bin
md5sum soc.bin
