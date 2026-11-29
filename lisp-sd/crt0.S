	.section .text.start
	.globl _start
_start:
	la sp, _stack_top
	la t0, __bss_start
	la t1, __bss_end
1:	bge t0, t1, 2f
	sw zero, 0(t0)
	addi t0, t0, 4
	j 1b
2:	la t0, __heap_start
	la t1, __heap_end
3:	bge t0, t1, 4f
	sw zero, 0(t0)
	addi t0, t0, 4
	j 3b
4:	call main
5:	j 5b
