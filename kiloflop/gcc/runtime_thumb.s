@ Functions that GCC's Thumb code calls because Thumb has no instruction for it. Only a build with -mthumb has these.
@
@ A `switch` calls __gnu_thumb1_case_... with the number of the case in r0. The table is right behind the call: at lr,
@ which is odd in Thumb code. Each entry says how many halfwords behind the table's start the case's code is.

        .syntax unified
        .text
        .thumb

        .global __gnu_thumb1_case_uqi
        .type   __gnu_thumb1_case_uqi, %function
        .thumb_func
__gnu_thumb1_case_uqi:                  @ unsigned byte entries
        push    {r1}
        mov     r1, lr
        lsrs    r1, r1, #1
        lsls    r1, r1, #1              @ the table
        ldrb    r1, [r1, r0]
        lsls    r1, r1, #1
        add     lr, lr, r1
        pop     {r1}
        bx      lr

        .global __gnu_thumb1_case_sqi
        .type   __gnu_thumb1_case_sqi, %function
        .thumb_func
__gnu_thumb1_case_sqi:                  @ signed byte entries
        push    {r1}
        mov     r1, lr
        lsrs    r1, r1, #1
        lsls    r1, r1, #1
        ldrsb   r1, [r1, r0]
        lsls    r1, r1, #1
        add     lr, lr, r1
        pop     {r1}
        bx      lr

        .global __gnu_thumb1_case_uhi
        .type   __gnu_thumb1_case_uhi, %function
        .thumb_func
__gnu_thumb1_case_uhi:                  @ unsigned halfword entries
        push    {r0, r1}
        mov     r1, lr
        lsrs    r1, r1, #1
        lsls    r1, r1, #1
        lsls    r0, r0, #1              @ the entry's offset in the table
        ldrh    r1, [r1, r0]
        lsls    r1, r1, #1
        add     lr, lr, r1
        pop     {r0, r1}
        bx      lr

        .global __gnu_thumb1_case_shi
        .type   __gnu_thumb1_case_shi, %function
        .thumb_func
__gnu_thumb1_case_shi:                  @ signed halfword entries
        push    {r0, r1}
        mov     r1, lr
        lsrs    r1, r1, #1
        lsls    r1, r1, #1
        lsls    r0, r0, #1
        ldrsh   r1, [r1, r0]
        lsls    r1, r1, #1
        add     lr, lr, r1
        pop     {r0, r1}
        bx      lr

@ long long __aeabi_llsr(long long value, int count), and so on: value in r0 and r1, count in r2.
        .arm

        .global __aeabi_llsr
        .type   __aeabi_llsr, %function
__aeabi_llsr:                           @ logical right
        subs    r3, r2, #32
        bpl     1f
        rsb     r3, r2, #32
        lsr     r0, r0, r2
        orr     r0, r0, r1, lsl r3
        lsr     r1, r1, r2
        bx      lr
1:      lsr     r0, r1, r3
        mov     r1, #0
        bx      lr

        .global __aeabi_lasr
        .type   __aeabi_lasr, %function
__aeabi_lasr:                           @ arithmetic right
        subs    r3, r2, #32
        bpl     1f
        rsb     r3, r2, #32
        lsr     r0, r0, r2
        orr     r0, r0, r1, lsl r3
        asr     r1, r1, r2
        bx      lr
1:      asr     r0, r1, r3
        asr     r1, r1, #31
        bx      lr

        .global __aeabi_llsl
        .type   __aeabi_llsl, %function
__aeabi_llsl:                           @ left
        subs    r3, r2, #32
        bpl     1f
        rsb     r3, r2, #32
        lsl     r1, r1, r2
        orr     r1, r1, r0, lsr r3
        lsl     r0, r0, r2
        bx      lr
1:      lsl     r1, r0, r3
        mov     r0, #0
        bx      lr

@ Thumb code has no instruction for this one, and ARM code does.
        .global __clzsi2
        .type   __clzsi2, %function
__clzsi2:
        clz     r0, r0
        bx      lr
