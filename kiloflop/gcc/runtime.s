@ Functions that GCC calls for arithmetic the CPU has no instruction for, made from those of the original compiler's
@ library. script.py lists the ones that only have another name there. These need their arguments or results moved. Each
@ has a section of its own, so that ld leaves out the ones a game doesn't use: its library may lack what they call.

        .syntax unified
        .arm

@ int __aeabi_fcmpge(float a, float b): a >= b is b <= a
        .section .text.__aeabi_fcmpge, "ax", %progbits
        .global __aeabi_fcmpge
        .type __aeabi_fcmpge, %function
__aeabi_fcmpge:
        mov     ip, r0
        mov     r0, r1
        mov     r1, ip
        b       _fleq

@ int __aeabi_dcmpge(double a, double b)
        .section .text.__aeabi_dcmpge, "ax", %progbits
        .global __aeabi_dcmpge
        .type __aeabi_dcmpge, %function
__aeabi_dcmpge:
        push    {r4, r5}
        mov     r4, r0
        mov     r5, r1
        mov     r0, r2
        mov     r1, r3
        mov     r2, r4
        mov     r3, r5
        pop     {r4, r5}
        b       _dleq

@ GCC wants quotient and remainder of a 64-bit division at once: the quotient in r0 and r1, the remainder in r2 and r3.
        .macro  divide_64 name, quotient, remainder
        .section .text.\name, "ax", %progbits
        .global \name
        .type \name, %function
\name:
        push    {r4-r7, lr}
        mov     r4, r0
        mov     r5, r1
        mov     r6, r2
        mov     r7, r3
        bl      \remainder
        push    {r0, r1}
        mov     r0, r4
        mov     r1, r5
        mov     r2, r6
        mov     r3, r7
        bl      \quotient
        pop     {r2, r3}
        pop     {r4-r7, pc}
        .endm

        divide_64 __aeabi_ldivmod, _ll_sdiv, _ll_mod
        divide_64 __aeabi_uldivmod, _ll_udiv, _ull_mod
