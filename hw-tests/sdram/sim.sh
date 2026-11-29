#!/bin/sh
# Behavioral simulation of the SDRAM test (iverilog):
#   1) clean run      -> expects "SDRAM TEST PASS errors=0 bytes=65536"
#   2) fault injection -> expects "SDRAM TEST FAIL errors=6" and
#      "FIRST word=5 exp=0005 got=fffa"
set -e
cd "$(dirname "$0")"
export PATH="$HOME/workspace/oss-cad/oss-cad-suite/bin:$PATH"
SRC="uart.v sdram_ctrl.v printer.v sdram_top.v sdram_model.v sim_top.v"
iverilog -o sim.vvp -s tb_sdram $SRC tb_sdram.v
vvp sim.vvp
iverilog -o sim_fail.vvp -s tb_sdram_fail $SRC tb_sdram_fail.v
vvp sim_fail.vvp
