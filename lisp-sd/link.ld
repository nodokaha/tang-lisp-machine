MEMORY {
  RAM (rwx) : ORIGIN = 0x00000000, LENGTH = 64K
}
SECTIONS {
  .text : {
    *(.text.start)
    *(.text*)
    *(.rodata*)
  } > RAM
  .data : { *(.data*) *(.sdata*) } > RAM
  .bss : {
    __bss_start = .;
    *(.bss*) *(.sbss*) *(COMMON)
    __bss_end = .;
  } > RAM
  /* PROG44: the heap regions live at fixed addresses so that code
     changes cannot move them (world files store raw pointers into
     these regions). Each region has a growth reserve; if a region
     outgrows its reserve the link fails on the overlap instead of
     silently shifting the layout. Order and addresses are part of
     the layout fingerprint (see gen_layout_id.py). */
  .heap_markbits 0x7800 : { *(.heap.markbits) } > RAM
  .heap_usedbits 0x7A00 : { *(.heap.usedbits) } > RAM
  .heap_bytes    0x7C00 : { *(.heap.bytes) } > RAM
  .heap_symtab   0x8000 : { *(.heap.symtab) } > RAM
  .heap_roots    0x9000 : { *(.heap.roots) } > RAM
  .heap_cells    0xA000 : { *(.heap.cells) } > RAM
  __heap_start = 0x7800;
  __heap_end = 0xF000;
  _stack_top = ORIGIN(RAM) + LENGTH(RAM);
}
