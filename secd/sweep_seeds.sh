#!/bin/sh
# sweep_seeds.sh — nextpnr seed sweep for the SECD SoC.
# yosys once (seed-independent), then nextpnr per seed; the
# best-Fmax seed gets packed into soc.bin (same tail as
# build_soc.sh). Results appended to build/soc/sweep.log.
set -e
cd "$(dirname "$0")"
OSS=${OSS:-$HOME/workspace/oss-cad/oss-cad-suite/bin}
export PATH="$OSS:$PATH"
mkdir -p build/soc
LOG=build/soc/sweep.log
echo "=== sweep start $(date) ===" >> "$LOG"

yosys -p 'read_verilog secd_cpu.v secd_pager.v uart.v tlhs_sink.v sd_boot.v sd_spi.v sdram_ctrl.v secd_top.v; synth_gowin -top top -json build/soc/soc.json' >> "$LOG" 2>&1

BEST_SEED=""
BEST_FMAX=0
for SEED in 1 2 3 4 5 6; do
  OUT=build/soc/seed$SEED
  mkdir -p "$OUT"
  nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
    --vopt cst=secd.cst \
    --vopt i2c_as_gpio --vopt sspi_as_gpio \
    --seed $SEED \
    --json build/soc/soc.json --write "$OUT/soc_pnr.json" --freq 50 \
    > "$OUT/pnr.log" 2>&1 || true
  # last Max-frequency line = post-route result; the number
  # sits right before " MHz" (a bare [0-9.]* grep would catch
  # the '.' in the clock name 'u_boot.clk' first)
  FMAX=$(grep 'Max frequency' "$OUT/pnr.log" | tail -1 \
         | sed 's/.*: \([0-9.]*\) MHz.*/\1/')
  echo "seed $SEED: Fmax ${FMAX:-unknown} MHz" >> "$LOG"
  if [ -n "$FMAX" ]; then
    BETTER=$(awk -v a="$FMAX" -v b="$BEST_FMAX" 'BEGIN{print (a>b)?1:0}')
    if [ "$BETTER" = "1" ]; then
      BEST_FMAX=$FMAX; BEST_SEED=$SEED
    fi
  fi
done

echo "best: seed $BEST_SEED Fmax $BEST_FMAX MHz" >> "$LOG"
PASS=$(awk -v a="$BEST_FMAX" 'BEGIN{print (a>=50.0)?1:0}')
if [ "$PASS" = "1" ] && [ -n "$BEST_SEED" ]; then
  gowin_pack -d GW5A-25A \
    --cpu_as_gpio --mspi_as_gpio --sspi_as_gpio --i2c_as_gpio \
    --ready_as_gpio --done_as_gpio --reconfign_as_gpio \
    -o build/soc/soc.fs "build/soc/seed$BEST_SEED/soc_pnr.json" >> "$LOG" 2>&1
  python3 ../fs2bin.py build/soc/soc.fs >> "$LOG" 2>&1
  mv ../top.bin soc.bin
  echo "packed seed $BEST_SEED -> soc.bin" >> "$LOG"
  md5sum soc.bin >> "$LOG"
else
  echo "NO SEED PASSED 50 MHz; soc.bin untouched" >> "$LOG"
fi
echo "=== sweep done $(date) ===" >> "$LOG"
