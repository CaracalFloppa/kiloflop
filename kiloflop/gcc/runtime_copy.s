@ GCC copies a larger structure by calling memcpy, where the original compiler puts the instructions in place. The memcpy
@ in that compiler's library copies one byte at a time, so a game that is quick with the original compiler can be slow
@ with GCC. link.py has the linker send every call of memcpy here (--wrap), unless the game or a mod says otherwise.
@
@ Whole words are copied, if source and target are both at a multiple of 4 and both in the main memory. Anything else is
@ left to the game's own memcpy, which is __real_memcpy here. Hardware registers, and memory that only takes or gives
@ bytes, so see the accesses that the game was written for. A target that begins inside the source goes there as well:
@ the order of the bytes shows in the result then.

        .syntax unified
        .arm
        .section .text.__wrap_memcpy, "ax", %progbits

        .equ    MAIN_MEMORY, 0x02               @ the first byte of its addresses

@ void *memcpy(void *target, const void *source, unsigned size)
        .global __wrap_memcpy
        .type   __wrap_memcpy, %function
__wrap_memcpy:
        orr     r3, r0, r1
        tst     r3, #3
        lsreq   r3, r0, #24
        cmpeq   r3, #MAIN_MEMORY
        lsreq   r3, r1, #24
        cmpeq   r3, #MAIN_MEMORY
        bne     __real_memcpy
        sub     r3, r0, r1
        cmp     r3, r2
        blo     __real_memcpy

        mov     ip, r0                          @ r0 is the result, and stays
        subs    r2, r2, #32
        blo     2f
        push    {r4-r10, lr}
1:      ldm     r1!, {r3-r10}
        stm     ip!, {r3-r10}
        subs    r2, r2, #32
        bhs     1b
        pop     {r4-r10, lr}
2:      adds    r2, r2, #32                     @ how much is left, less than 32
        bxeq    lr
3:      subs    r2, r2, #4
        ldrhs   r3, [r1], #4
        strhs   r3, [ip], #4
        bhi     3b
        bxeq    lr
        add     r2, r2, #4                      @ 1 to 3
4:      ldrb    r3, [r1], #1
        strb    r3, [ip], #1
        subs    r2, r2, #1
        bne     4b
        bx      lr
