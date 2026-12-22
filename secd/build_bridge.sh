#!/bin/sh
# build_bridge.sh — SD ブリッジ bitstream の合成。
# デュアルパーパスピン解放は build_soc.sh と同じ必須条件。
set -e
cd "$(dirname "$0")"
OSS=${OSS:-$HOME/workspace/oss-cad/oss-cad-suite/bin}
export PATH="$OSS:$PATH"
mkdir -p build/bridge
yosys -p 'read_verilog uart.v sd_spi.v sd_bridge.v; synth_gowin -top top -json build/bridge/bridge.json'
nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
  --vopt cst=sd_bridge.cst \
  --vopt i2c_as_gpio --vopt sspi_as_gpio \
  --json build/bridge/bridge.json \
  --write build/bridge/bridge_pnr.json --freq 50
gowin_pack -d GW5A-25A \
  --cpu_as_gpio --mspi_as_gpio --sspi_as_gpio --i2c_as_gpio \
  --ready_as_gpio --done_as_gpio --reconfign_as_gpio \
  -o build/bridge/bridge.fs build/bridge/bridge_pnr.json
python3 ../fs2bin.py build/bridge/bridge.fs
mv ../top.bin build/bridge/bridge.bin
md5sum build/bridge/bridge.bin
