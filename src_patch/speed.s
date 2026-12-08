| Co-op speed (docs/ACCURACY.md, Fixed 82): the slot loops of the enemy
| passes and sprite builds in fewer cycles, the same RAM and VDP writes.
| Each routine below states the code it replaces and what it keeps.
| The code sits after all the other files' constant data (link.ld puts
| .rodata* after .text*; this is the last object), so adding it moves no
| data the game uploads by DMA.

    .section .rodata.speed

| ---------------------------------------------------------------------------
| The stage 1-2 sprite build's slot loop ($B258; the type table at $B2B4 is
| inplace/spr12.s). $B282: `jmp spr12_top` over `move.w d4,d0` / `move.w
| d7,d1` / `moveq #1,d2`; $B36A (where every draw routine comes back): `jmp
| spr12_tail` over `add.w d0,d4` / `sub.w d0,d7`. An empty slot went to
| $B392 (the last entry's link cleared once anything is in the buffer, d0 = d1
| = 0) and through the sums; a live slot off the screen checked its type
| against the build's list ($30DBF: the fault at $B3A4 for any other) and did
| the same. Now both take the clear and the next slot directly; d0-d2 are
| set again at every live slot and after the loop ($B37C), as before, and d3
| is the type as before.
    .global spr12_top, spr12_tail
spr12_top:
    tst.b   4(%a4)
    beq.s   2f                      | empty
    move.w  %d4,%d0
    move.w  %d7,%d1
    moveq   #1,%d2
    tst.b   5(%a4)
    bne.s   1f                      | on the screen: $B2B4, the type table
    moveq   #0,%d3
    move.b  10(%a4),%d3
    cmpi.w  #17,%d3
    bhi.s   9f
    move.l  #0x30DBF,%d0
    btst    %d3,%d0
    beq.s   9f
2:  tst.w   %d4
    beq.s   3f
    andi.w  #0xFF00,-6(%a5)
3:  lea     48(%a4),%a4
    dbf     %d6,spr12_top
    jmp     0xB378
1:  jmp     0xB2B4
9:  jmp     0xB3A4
spr12_tail:
    add.w   %d0,%d4
    sub.w   %d0,%d7
    add.w   %d1,%d5
    lea     48(%a4),%a4
    dbf     %d6,spr12_top
    jmp     0xB378

| ---------------------------------------------------------------------------
| The stage 1-2 enemy pass's slot loop ($69A2, from se_objpass). $69CA: `jmp
| op12_top` over the slot counter's `move.w d7,d0` / `addq.w #1,d0`; $6BFC
| (the next slot, where every path ends): `jmp op12_next` over `adda.w #48,a4`;
| $6B04 (after a handler, for the hit tests): `jmp op12_hit` over `jmp
| $114CDA`. A live slot went from its type (the table at $69FA) through
| $114C90 (the touch test on every fourth frame of each slot), $6A88, the
| handler pick obj_dispatch (glue.s) and its stub: four jumps and a table.
| Now the table's index jumps straight to the stub's `moveq #k,d4` / `jmp
| target`, with the same registers (d0-d2 as $114C90 or $BD9E left them, d4
| = k) and the flags of that moveq. $114CDA (odd frames: the type-13 extra
| test $114D76, which does nothing for any other type; even frames: the hit
| tests at $6B0C once a weapon is out, 50(a3)) is inlined, the call made for
| type 13 only.
    .global op12_top, op12_next, op12_hit
op12_top:
    tst.b   4(%a4)
    beq.w   6f
op12_live:
    move.w  %d7,%d0
    addq.w  #1,%d0
    move.b  %d0,7(%a3)              | (d0 is the slot + 1 until the touch test)
    moveq   #0,%d4
    move.b  10(%a4),%d4
    cmpi.w  #18,%d4
    bcc.s   8f
    move.b  1f(%pc,%d4.w),%d4       | 8 * the stub's number
    bmi.s   8f
    add.b   6(%a3),%d0              | $114C90 (the slot + 1 is the byte at 7(a3))
    andi.w  #3,%d0
    beq.w   5f
4:  jmp     2f(%pc,%d4.w)
8:  move.b  10(%a4),%d0             | the type, as the original had it in d0
    jmp     0x69F4                  | the fault (type out of range)
1:  .byte   0x30, 0x18, 0x68, 0x28, 0x60, 0x20, 0xFF, 0x40, 0x38, 0xFF, 0x48, 0x00, 0xFF, 0xFF, 0x70, 0xFF, 0x08, 0x10
    .macro  op12s k, at             | 8 bytes each (jmp kept absolute long)
    moveq   #\k,%d4
    .word   0x4EF9
    .long   \at
    .endm
2:  op12s 0, 0x6ADC
    op12s 1, 0x6AE2
    op12s 2, 0x6AE2
    op12s 3, f12_t1
    op12s 4, 0x6D7C
    op12s 5, 0x6E02
    op12s 6, 0x6E7C
    op12s 7, 0x6EE4
    op12s 8, 0x6EEE
    op12s 9, f12_ta
    op12s 10, 0x6AE2
    op12s 11, 0x6AE2
    op12s 12, 0x6F4E
    op12s 13, 0x6FA4
    op12s 14, 0x6F44
5:  lsr.w   #3,%d4                  | the stub's number, as the original had it
    move.w  (%a3),%d0               | $114CA6: the touch test
    move.w  2(%a3),%d1
    moveq   #0,%d2
    move.b  25(%a4),%d2
    cmpi.w  #11,%d2
    bcc.s   9f
    lsl.w   #3,%d2
    move.l  %a3,-(%sp)
    lea     0x2AC3C,%a3
    adda.w  %d2,%a3
    jsr     0xBD9E
    movea.l (%sp)+,%a3
    lsl.w   #3,%d4
    bra.w   4b
9:  jmp     0x6C96                  | the fault (size class out of range)
op12_hit:
    btst    #0,6(%a3)
    bne.s   1f
    tst.w   50(%a3)
    beq.s   op12_next
    jmp     0x6B0C
1:  cmpi.b  #13,10(%a4)
    bne.s   op12_next
    move.l  %a0,-(%sp)
    movea.l 12(%a3),%a0
    jsr     0x114D76
    movea.l (%sp)+,%a0
op12_next:
    lea     48(%a4),%a4
    dbf     %d7,op12_top
    jmp     0x6C04
| A run of empty slots: each set the slot counter 7(a3) (= d7 + 1, through
| d0's low word) and went on; nothing reads it before the next live slot sets
| it again or the pass clears it at the end ($6C04), so only d0 is kept: its
| low word is 1 when the last slot was empty, as before.
6:  lea     48(%a4),%a4
    dbf     %d7,7f
    move.w  #1,%d0
    jmp     0x6C04
7:  tst.b   4(%a4)
    beq.s   6b
    bra.w   op12_live

| ---------------------------------------------------------------------------
| Waiting enemies off the screen. Each handler below saved and restored 11
| registers and went through its state tests to change nothing; these take
| the same tests up front and return what the handler returned (d0 = 0, the
| flags of its last test), everything else to the handler as before.

| Type 1 in stages 1-2 (the crows, $44FE; from $6CB8): state 1, waiting
| (+8 = 0, +9 = 0), off the screen (+5 = 0), +6 = 3 or 5 (4 is another
| path, anything else the fault). `jmp t1_entry` over `movem.l
| d4-a0/a3-a6,-(sp)` and the opcode of `tst.b 4(a4)`.
    .global t1_entry
t1_entry:
    cmpi.b  #1,7(%a4)
    bne.s   9f
    tst.b   8(%a4)
    bne.s   9f
    tst.b   9(%a4)
    bne.s   9f
    cmpi.b  #1,10(%a4)
    bne.s   9f
    move.b  6(%a4),%d0
    cmpi.b  #3,%d0
    beq.s   1f
    cmpi.b  #5,%d0
    bne.s   9f
1:  tst.b   4(%a4)
    beq.s   9f
    tst.b   5(%a4)
    bne.s   9f
    moveq   #0,%d0                  | +9 as $4804 loads it; Z set as by $486A
    rts
9:  movem.l %d4-%d7/%a0/%a3-%a6,-(%sp)
    tst.b   4(%a4)
    jmp     0x4506

| Type 10 in every stage (the window devils of stage 2 and their kin, $11B1BC;
| from $6D22 and $105976 through $A536): state 0 with its set-up done (+8
| non-zero), off the screen; not an Astaroth shot picture (+41 = $A5,
| hook_ast_shot). `jmp ta_entry` over `movem.l d4-a0/a3-a6,-(sp)` and the
| opcode of `tst.b 4(a4)`.
    .global ta_entry
ta_entry:
    tst.b   7(%a4)
    bne.s   9f
    cmpi.b  #10,10(%a4)
    bne.s   9f
    cmpi.b  #0xA5,41(%a4)
    beq.s   9f
    tst.b   8(%a4)
    beq.s   9f
    tst.b   4(%a4)
    beq.s   9f
    tst.b   5(%a4)
    bne.s   9f
    moveq   #0,%d0                  | +7 as $11B1D2 loads it; Z set as by $11BA92
    rts
9:  movem.l %d4-%d7/%a0/%a3-%a6,-(%sp)
    tst.b   4(%a4)
    jmp     0x11B1C4

| ---------------------------------------------------------------------------
| The stage 3-6 enemy pass's slot loop ($1055D4, from se_objpass2), as
| op12 for stages 1-2. $1055DA: `jmp op36_top` over the slot counter's
| `move.w d7,d0` / `addq.w #1,d0`; $10583C (the next slot): `jmp op36_next`
| over `clr.w $FFC9D8`; $105790 (after a handler): `jmp op36_hit` over `jmp
| $114D50`. A live slot went $1055EA -> $114BF2 (the type's index, table
| $114C22) -> $1056C0 -> $114D06 (the touch test on every fourth frame) ->
| $1056E8 -> $114C18 (the handler from the table at $114C48, pushed and
| entered by rts after `lsr.w #2,d4`). Now one table of `moveq #4k,d4` /
| `lsr.w #2,d4` / `jmp handler`: the same d0-d2, d4 = k and the flags of that
| lsr (X clear). After the handler, odd frames ran $114D76 for every slot
| (only type 13 does anything there), even frames dragon_wtest (unchanged).
| The first slot comes in at op36_first (the hook at $1055DA): an empty one
| clears $FFC9D8 as its pass end did, then empty runs go as in op12 (their
| clears repeat the one after the slot before).
    .global op36_first, op36_top, op36_next, op36_hit
op36_first:
    tst.b   4(%a4)
    bne.s   op36_live
    clr.w   0xFFC9D8
    bra.w   6f
op36_top:
    tst.b   4(%a4)
    beq.w   6f
op36_live:
    move.w  %d7,%d0
    addq.w  #1,%d0
    move.b  %d0,7(%a3)
    moveq   #0,%d4                  | $114BF2
    move.b  10(%a4),%d4
    cmpi.w  #18,%d4
    bhi.s   8f
    add.w   %d4,%d4
    move.w  1f(%pc,%d4.w),%d4       | 16 * the stub's number
    bmi.s   8f
    add.b   6(%a3),%d0              | $114D06 (d0, the slot + 1, is the byte at 7(a3))
    andi.w  #3,%d0
    beq.w   5f
4:  jmp     2f(%pc,%d4.w)
8:  moveq   #17,%d4                 | $114C10: the fault
    jmp     0x10587A
1:  .word   6*16, 3*16, 13*16, 5*16, 12*16, 4*16, 16*16, 8*16, 7*16, 15*16, 9*16, 0, 11*16, 17*16, 14*16, -1, 1*16, 2*16, 10*16
    .macro  op36s k, at             | 16 bytes each
    moveq   #4*\k,%d4
    lsr.w   #2,%d4
    .word   0x4EF9
    .long   \at
    .word   0, 0, 0
    .endm
2:  op36s 0, 0x105764
    op36s 1, 0x10576C
    op36s 2, 0x10576C
    op36s 3, f36_t1
    op36s 4, 0x1059C2
    op36s 5, 0x105A5A
    op36s 6, 0x105AD6
    op36s 7, 0x105B40
    op36s 8, 0x105B4A
    op36s 9, f36_ta
    op36s 10, 0x105942
    op36s 11, 0x105902
    op36s 12, 0x105B9E
    op36s 13, 0x105BEE
    op36s 14, 0x105C4E
    op36s 15, 0x105C58
    op36s 16, 0x105C6C
    op36s 17, 0x105C62
5:  lsr.w   #4,%d4                  | the stub's number, as the original had it
    move.w  (%a3),%d0               | $114D1C: the touch test
    move.w  2(%a3),%d1
    moveq   #0,%d2
    move.b  25(%a4),%d2
    cmpi.w  #11,%d2
    bcc.s   9f
    lsl.w   #3,%d2
    move.l  %a3,-(%sp)
    lea     0x2AC3C,%a3
    adda.w  %d2,%a3
    jsr     0xBD9E
    movea.l (%sp)+,%a3
    lsl.w   #4,%d4
    bra.w   4b
9:  jmp     0x10587A                | the fault (size class out of range)
op36_hit:
    btst    #0,6(%a3)
    bne.s   1f
    jmp     dragon_wtest            | as $114D58
1:  cmpi.b  #13,10(%a4)
    bne.s   op36_next
    move.l  %a0,-(%sp)              | $114D64
    movea.l 12(%a3),%a0
    jsr     0x114D76
    movea.l (%sp)+,%a0
op36_next:
    clr.w   0xFFC9D8
    lea     48(%a4),%a4
    dbf     %d7,op36_top
    jmp     0x10584A
6:  lea     48(%a4),%a4
    dbf     %d7,7f
    move.w  #1,%d0
    jmp     0x10584A
7:  tst.b   4(%a4)
    beq.s   6b
    bra.w   op36_live

| Type 1 in stages 3-6 ($10505C; from $10589E): state 1, waiting (+8 = 0,
| +9 non-zero), off the screen, +6 = 2 (anything else the fault). `jmp
| t1b_entry` over `movem.l d4-a0/a3-a6,-(sp)` and the opcode of `tst.b 4(a4)`.
    .global t1b_entry
t1b_entry:
    cmpi.b  #1,7(%a4)
    bne.s   9f
    tst.b   8(%a4)
    bne.s   9f
    tst.b   9(%a4)
    beq.s   9f
    cmpi.b  #1,10(%a4)
    bne.s   9f
    cmpi.b  #2,6(%a4)
    bne.s   9f
    tst.b   4(%a4)
    beq.s   9f
    tst.b   5(%a4)
    bne.s   9f
    moveq   #0,%d0                  | +8 as $10513C loads it; Z set as by $10518C
    rts
9:  movem.l %d4-%d7/%a0/%a3-%a6,-(%sp)
    tst.b   4(%a4)
    jmp     0x105064

| ---------------------------------------------------------------------------
| The type-5 handler $3420 (stages 3-6 from $1059C2, stages 1-2 from $6DF0)
| copies the slot (48 bytes) and its 16-byte extension into the work buffer
| at 16(a3) and back after the state routine, each with a dbf loop of
| move.l; the same moves unrolled. $3448: `jmp t5_in` over the copy in, back
| at $3460 with a0 and a2 past the copies and d0 = $FFFF as the loops left
| them; $34B4: `jmp t5_out` over the copy back, on to $34D4 as `bra.s` there
| did (d0 is then the result, a0-a2 restored).
    .global t5_in, t5_out
t5_in:
    move.l  #0xFFFF,%d0             | (first: the flags are the last move's)
    movea.l %a4,%a0
    movea.l 16(%a3),%a2
    .rept   12
    move.l  (%a0)+,(%a2)+
    .endr
    movea.l %a1,%a0
    .rept   4
    move.l  (%a0)+,(%a2)+
    .endr
    jmp     0x3460
t5_out:
    move.l  #0xFFFF,%d0
    movea.l %a4,%a0
    .rept   12
    move.l  (%a2)+,(%a0)+
    .endr
    .rept   4
    move.l  (%a2)+,(%a1)+
    .endr
    jmp     0x34D4

| The same in the type-8 handler $7149C (stage 6's, from $105B40 via $71F32):
| $714C2 `jmp t8_in` over the copy in (this one steps a1 itself; the caller's
| a1/a2/a4 are back from the stack at $714DC), back at $714D4; $714E0 `jmp
| t8_out` over the copy back, on to $714F8 as its `bra.s` did.
    .global t8_in, t8_out
t8_in:
    move.l  #0xFFFF,%d0
    movea.l %a4,%a0
    .rept   12
    move.l  (%a0)+,(%a2)+
    .endr
    .rept   4
    move.l  (%a1)+,(%a2)+
    .endr
    jmp     0x714D4
t8_out:
    move.l  #0xFFFF,%d0
    movea.l %a4,%a0
    .rept   12
    move.l  (%a2)+,(%a0)+
    .endr
    .rept   4
    move.l  (%a2)+,(%a1)+
    .endr
    jmp     0x714F8

| ---------------------------------------------------------------------------
| Every stage loop copies the 128 bytes at $FF9600 to $FF9800 once an
| update with a dbf loop of move.l (`lea $FF9600,a0` / `lea $FF9800,a1` /
| `moveq #31,d0` / loop); `jsr copy9600` + `bra.s` over it: the same moves
| unrolled, a0/a1 past the copies and d0 = $FFFF as the loop left them, the
| flags of the last move.
    .global copy9600
copy9600:
    move.l  #0xFFFF,%d0
    lea     0xFF9600,%a0
    lea     0xFF9800,%a1
    .rept   32
    move.l  (%a0)+,(%a1)+
    .endr
    rts

| ---------------------------------------------------------------------------
| The HUD rows ($11AE4E, every update in every stage): 73 words from
| $FFD810 and $FFC5D0 to five VRAM rows, each a dbf loop of `move.w
| (a0)+,$C00000`. `jmp hud_rows` over its entry: the same control and data
| writes in the same order, the data port in a1, every register as it was
| and the flags of the last word written.
| While the attract overlay runs, the rows it draws over in the same update
| are left out (the overlay rewrote them after this, the HUD never showed
| there; written, they flashed blank when an update started in the picture).
    .global hud_rows
hud_rows:
    movem.l %d0-%d1/%a0-%a1,-(%sp)
    move.w  #0x8F02,0xC00004
    moveq   #0,%d1
    cmpi.w  #1,0xFF7FFC             | the attract overlay ($11CE5C) runs this update:
    bne.s   0f
    move.w  0xFF86A0,%d0            | its mode, 1 the logo, 2 the high score table
    moveq   #0x1F,%d1               | the table covers rows 0-29: all five
    cmpi.w  #2,%d0
    beq.s   0f
    moveq   #0,%d1
    cmpi.w  #1,%d0
    bne.s   0f
    moveq   #0x11,%d1               | the logo, rows 8-11: rows 8, 9
    tst.b   0xFF5008
    beq.s   0f
    moveq   #0x13,%d1               | the Makaimura logo, rows 6-12: 8, 12, 9
0:  lea     0xFFD810,%a0
    lea     0xC00000,%a1
    btst    #0,%d1
    bne.s   1f
    move.l  #0x64080003,0xC00004    | row 8
    .rept   26
    move.w  (%a0)+,(%a1)
    .endr
    bra.s   2f
1:  lea     52(%a0),%a0
2:  btst    #1,%d1
    bne.s   1f
    move.l  #0x660C0003,0xC00004    | row 12
    .rept   22
    move.w  (%a0)+,(%a1)
    .endr
    bra.s   2f
1:  lea     44(%a0),%a0
2:  btst    #2,%d1
    bne.s   1f
    move.l  #0x69240003,0xC00004    | row 18
    .rept   5
    move.w  (%a0)+,(%a1)
    .endr
    bra.s   2f
1:  lea     10(%a0),%a0
2:  btst    #3,%d1
    bne.s   1f
    move.l  #0x6A240003,0xC00004    | row 20
    .rept   5
    move.w  (%a0)+,(%a1)
    .endr
1:  btst    #4,%d1
    bne.s   1f
    move.l  #0x64940003,0xC00004    | row 9
    lea     0xFFC5D0,%a0
    .rept   15
    move.w  (%a0)+,(%a1)
    .endr
1:  tst.w   0xFFC5EC                | the flags of the last word, written or not
    movem.l (%sp)+,%d0-%d1/%a0-%a1
    rts

| ---------------------------------------------------------------------------
| The waiting crows and type-10 enemies of t1_entry / t1b_entry / ta_entry,
| straight from the passes' handler tables: their preambles ($6CB8, $6D22,
| $10589E, $105976) copy the pass context into the type's block at $FFC620
| (+0-10; +11 from the type's byte at $FFC8A1 / $FFC8AA, copied back
| unchanged after the call), type 1 also the slot to $FFC634 and its marker
| $FFC630 = 22 then 23, type 10 the long at +40 to $FFC630; then they call
| the handler and come back with a2 = the pass context, a3 restored, d0 = 0.
| The same writes and registers here, then the pass goes on as from the
| preamble's end: the next slot ($6BFC) for stages 1-2 (the slot is off the
| screen), the hit-test step ($105790) for stages 3-6. Anything else goes to
| the preamble with d4 and the flags as the table set them.
    .macro  ctx620                  | the preambles' copy (a2 = $FFC620, a3 = the pass context)
    lea     0xFFC620,%a2
    move.l  (%a3),(%a2)
    move.w  4(%a3),4(%a2)
    move.w  48(%a3),6(%a2)
    move.b  6(%a3),8(%a2)
    move.b  7(%a3),9(%a2)
    move.b  8(%a3),10(%a2)
    .endm
f12_t1:
    bsr.w   t1_wait
    bne.s   9f
    ctx620
    move.l  %a4,0xFFC634
    move.w  #23,0xFFC630
    move.b  0xFFC8A1,11(%a2)
    movea.l %a3,%a2
    moveq   #0,%d0
    bra.w   op12_next
9:  moveq   #3,%d4
    jmp     0x6CB8
f12_ta:
    bsr.w   ta_wait
    bne.s   9f
    ctx620
    move.l  40(%a3),16(%a2)
    move.b  0xFFC8AA,11(%a2)
    movea.l %a3,%a2
    moveq   #0,%d0
    bra.w   op12_next
9:  moveq   #9,%d4
    jmp     0x6D22
f36_t1:
    bsr.w   t1b_wait
    bne.s   9f
    ctx620
    move.l  %a4,0xFFC634
    move.w  #23,0xFFC630
    move.b  0xFFC8A1,11(%a2)
    movea.l %a3,%a2
    moveq   #0,%d0
    bra.w   op36_hit
9:  moveq   #4*3,%d4
    lsr.w   #2,%d4
    jmp     0x10589E
f36_ta:
    bsr.w   ta_wait
    bne.s   9f
    ctx620
    move.l  40(%a3),16(%a2)
    move.b  0xFFC8AA,11(%a2)
    movea.l %a3,%a2
    moveq   #0,%d0
    bra.w   op36_hit
9:  moveq   #4*9,%d4
    lsr.w   #2,%d4
    jmp     0x105976
| Z set: the slot is waiting off the screen as the entries above test (the
| type is the table's; +4 is set). No register changes.
t1_wait:
    cmpi.b  #1,7(%a4)
    bne.s   9f
    tst.b   8(%a4)
    bne.s   9f
    tst.b   9(%a4)
    bne.s   9f
    cmpi.b  #3,6(%a4)
    beq.s   1f
    cmpi.b  #5,6(%a4)
    bne.s   9f
1:  tst.b   5(%a4)
9:  rts
t1b_wait:
    cmpi.b  #1,7(%a4)
    bne.s   9f
    tst.b   8(%a4)
    bne.s   9f
    tst.b   9(%a4)
    beq.s   8f
    cmpi.b  #2,6(%a4)
    bne.s   9f
    tst.b   5(%a4)
9:  rts
8:  andi.b  #0xFB,%ccr              | Z clear
    rts
ta_wait:
    tst.b   7(%a4)
    bne.s   9f
    cmpi.b  #0xA5,41(%a4)
    beq.s   8f
    tst.b   8(%a4)
    beq.s   8f
    tst.b   5(%a4)
9:  rts
8:  andi.b  #0xFB,%ccr              | Z clear
    rts

| ---------------------------------------------------------------------------
| The multi-piece sprite builder $705C8 (stage 6's type 8, from the stage
| 3-6 build): for each piece of a live, on-screen object, a position test
| against the camera and, for a piece it draws, an attribute fix-up that
| compares the object with two pointers in a6's block (8, 12: the fault at
| $706EA for anything else) and tests the stage. $7064C: `jmp pieces8` over
| `subq.w #1,d7` / `move.w (a2),d2` / `add.w (a1),d2`. The object's parts of
| both tests are worked out once (x: +(a1) -(a3) +15 in a0, y: 239 +2(a3)
| -2(a1) in a4, the attribute's addend in d6's high word); the same word
| sums, entries, counters and d2/d3/a2/a5/d7 as the loop left them, then on
| to the next object at $706DC. An object that matches neither pointer takes
| the loop as before (it faults at its first drawn piece). a0 and d6 are
| restored by $705C8's exit, a4 here.
    .global pieces8
pieces8:
    subq.w  #1,%d7
    swap    %d6
    cmpa.l  8(%a6),%a1
    beq.s   1f
    cmpa.l  12(%a6),%a1
    bne.w   8f
    move.w  #36,%d6
    cmpi.b  #5,0xFFC512
    bne.s   2f
    addq.w  #8,%d6
    bra.s   2f
1:  clr.w   %d6
    cmpi.b  #5,0xFFC512
    bne.s   2f
    subi.w  #640,%d6
2:  swap    %d6
    move.l  %a4,-(%sp)
    move.w  (%a1),%d2
    sub.w   (%a3),%d2
    addi.w  #15,%d2
    movea.w %d2,%a0
    move.w  #239,%d2
    add.w   2(%a3),%d2
    sub.w   2(%a1),%d2
    movea.w %d2,%a4
3:  move.w  (%a2),%d2
    add.w   %a0,%d2
    cmpi.w  #270,%d2
    bhi.s   6f
    move.w  2(%a2),%d3
    add.w   %a4,%d3
    cmpi.w  #238,%d3
    bhi.s   6f
    tst.w   %d5
    beq.s   5f
    tst.w   %d4
    beq.s   4f
    move.b  %d4,-5(%a5)
4:  addi.w  #113,%d2
    addi.w  #113,%d3
    move.w  %d3,(%a5)+
    move.w  #0x0500,(%a5)+
    move.w  4(%a2),(%a5)
    swap    %d6
    add.w   %d6,(%a5)+
    swap    %d6
    move.w  %d2,(%a5)+
    addq.w  #1,%d4
    addq.w  #1,%d0
    subq.w  #1,%d5
    bra.s   6f
5:  addq.w  #1,%d1
6:  addq.l  #6,%a2
    dbf     %d7,3b
    movea.l (%sp)+,%a4
    jmp     0x706DC
8:  swap    %d6
    jmp     0x7064E

| ---------------------------------------------------------------------------
| The sound driver's YM2612 queue (stage scroll stalls, docs/ACCURACY.md).
| Every register write the driver makes goes through $11CB5C (d0 = part, d1 =
| register, d2 = value): take the Z80 bus, put the three bytes in the Z80's
| ring ($A01200, 255 entries, write index $A01000, read index $A01001),
| give the bus back. One write cost ~250 cycles that way, and a tick with
| many (a note burst, or the restore after a sound effect, sound_scan in
| glue.s: up to ~200) took 30-80+ lines of a game update.
| Now, during the driver's tick ($11C6E6, interrupts masked), the writes go
| to a buffer in 68000 RAM and are copied into the ring under one bus
| request before the tick's PCM part, at its end, and whenever 255 are
| waiting. The ring gets
| the same bytes in the same order, $A01000/$FF8400/$FF8401/$FF8408 end as
| before, a full ring waits for the Z80 as before (the same 4,096 tries and
| fault $9C); only the moment the Z80 sees them moves, by at most the rest of
| the tick (~1 ms). Writes outside the tick (sound requests, sound_pause)
| take the original path.
    .equ    YMQ_ON,  0xFF4800       | 'YM' while the tick runs
    .equ    YMQ_P,   0xFF4802       | next free byte of the buffer (long)
    .equ    YMQ_BUF, 0xFF4806
    .equ    YMQ_END, YMQ_BUF + 255 * 3

| $11C6E6: `jmp ym_begin` over `move.w sr,-(sp)` / `move.w #$2700,sr`
    .global ym_begin, ym_end, ym_q, ym_flush
ym_begin:
    move.w  %sr,-(%sp)
    move.w  #0x2700,%sr
    move.l  #YMQ_BUF,YMQ_P
    move.w  #0x594D,YMQ_ON
    jmp     0x11C6EC

| $11C736: `jmp ym_end` over `movem.l (sp)+,d0-a5` / `move.w (sp)+,sr`
ym_end:
    bsr.w   ym_flush
    clr.w   YMQ_ON
    movem.l (%sp)+,%d0-%d7/%a0-%a5
    move.w  (%sp)+,%sr
    rts

| $11CC02 (the tick's PCM stream: the Z80's sample ring at $A01100 and its
| flags $A01002-$A01005): `jmp ym_pcm` over `tst.b $FF83C0`. The YM writes
| buffered so far (the music's four steps) go into the ring first, so the Z80
| finds them before this part's flags, as it did; the restore after it is
| buffered again and goes at the tick's end, as it came after it.
    .global ym_pcm
ym_pcm:
    bsr.w   ym_flush
    tst.b   0xFF83C0
    jmp     0x11CC08

| $11CB5C: `jmp ym_q; nop` over `movem.l d3-d5/a0,-(sp)` / `move.w #$FFF,d5`
ym_q:
    cmpi.w  #0x594D,YMQ_ON
    beq.s   1f
    movem.l %d3-%d5/%a0,-(%sp)      | outside the tick: the original
    move.w  #0xFFF,%d5
    jmp     0x11CB64
1:  move.l  %a0,-(%sp)
    movea.l YMQ_P,%a0
    move.b  %d0,(%a0)+
    move.b  %d1,(%a0)+
    move.b  %d2,(%a0)+
    move.l  %a0,YMQ_P
    cmpa.l  #YMQ_END,%a0
    movea.l (%sp)+,%a0
    bcc.w   ym_flush
    rts

| The buffer into the ring, as $11CB5C would have put each entry: the ring's
| free entries are worked out once (write index d3, read index d2: full when
| d3 + 1 = d2) and runs of entries copied up to them or to the ring's end
| (index 255, then $A01200 again); a full ring is waited on as there.
ym_flush:
    movem.l %d0-%d6/%a0-%a2,-(%sp)
    lea     YMQ_BUF,%a1
    movea.l YMQ_P,%a2
    cmpa.l  %a2,%a1
    beq.w   9f
    jsr     0x11CD24                | take the Z80 bus
    movea.l 0xFF8408,%a0
    moveq   #0,%d3
    move.b  0xA01000,%d3
    move.b  0xA01001,%d2            | the Z80 is stopped while we hold its bus
1:  move.w  #0xFFF,%d5
2:  move.b  %d2,%d4
    sub.b   %d3,%d4
    subq.b  #1,%d4                  | free entries
    bne.s   3f
    move.b  %d3,0xA01000            | full: what's in so far, then wait
    move.l  %a0,0xFF8408
    jsr     0x11CD3E
    moveq   #31,%d1
5:  dbf     %d1,5b
    jsr     0x11CD24
    move.b  0xA01001,%d2
    dbf     %d5,2b
    move.l  #0x9C,0xFFC9DC
    jmp     0xB56
3:  moveq   #0,%d6
    move.b  %d4,%d6                 | k = min(free, to the ring's end, left)
    move.w  #256,%d0
    sub.w   %d3,%d0
    cmp.w   %d0,%d6
    bls.s   4f
    move.w  %d0,%d6
4:  move.l  %a2,%d0
    sub.l   %a1,%d0
    divu    #3,%d0
    cmp.w   %d0,%d6
    bls.s   6f
    move.w  %d0,%d6
6:  add.w   %d6,%d3
    subq.w  #1,%d6
7:  move.b  (%a1)+,(%a0)+
    move.b  (%a1)+,(%a0)+
    move.b  (%a1)+,(%a0)+
    dbf     %d6,7b
    cmpi.w  #256,%d3
    bcs.s   8f
    moveq   #0,%d3
    lea     0xA01200,%a0
8:  cmpa.l  %a2,%a1
    bcs.s   1b
    move.l  %a0,0xFF8408
    move.b  %d3,0xA01000
    move.b  0xA01000,0xFF8400
    move.b  0xA01001,0xFF8401
    jsr     0x11CD3E                | give it back
    move.l  #YMQ_BUF,YMQ_P
9:  movem.l (%sp)+,%d0-%d6/%a0-%a2
    rts

| $11CADC (patch_gng.py points the jmp here instead of glue.s sound_scan):
| the restore after a sound effect, the same requests sent in the same order
| with the same values as sound_scan (which see), in fewer steps: a request
| byte is cleared at once (sound_scan cleared each of its set bits), its bits
| with no cached value are dropped by one AND, and only the set bits are
| visited, and each write goes into ym_q's buffer directly. Registers as
| there: d0-d7/a0-a2 saved by $11CAD8's movem (so d0-d2 needn't be ym_q's).
    .global scan_fast
scan_fast:
    lea     0xFF8650,%a1            | request bits, 512
    lea     0xFF8410,%a2            | cached values; their valid bits at +$200
    moveq   #0,%d6
    suba.l  %a0,%a0                 | a0: the buffer's next byte in the tick, 0 outside
    cmpi.w  #0x594D,YMQ_ON
    bne.s   1f
    movea.l YMQ_P,%a0
1:  tst.l   (%a1,%d6.w)
    bne.s   2f
    addq.w  #4,%d6
    cmpi.w  #64,%d6
    bcs.s   1b
    bra.w   scan_end
2:  moveq   #3,%d7
3:  move.b  (%a1,%d6.w),%d4
    beq.w   7f
    clr.b   (%a1,%d6.w)
    move.w  %d6,%d0
    addi.w  #0x200,%d0
    move.b  (%a2,%d0.w),%d3         | valid bits of this byte
    move.w  %d6,%d0
    andi.w  #0x1F,%d0
    cmpi.w  #0x14,%d0               | $A0-$A7 / $1A0-$1A7: frequencies in pairs
    bne.s   5f
    moveq   #0,%d5
4:  move.b  %d4,%d0
    lsr.b   #4,%d0
    or.b    %d4,%d0
    btst    %d5,%d0
    beq.s   41f
    addq.w  #4,%d5                  | $A4+c, then $A0+c
    bsr.w   sendc
    subq.w  #4,%d5
    bsr.w   sendc
41: addq.w  #1,%d5
    cmpi.w  #3,%d5
    bcs.s   4b
    andi.b  #0x88,%d4               | bits 3 and 7 are left
5:  and.b   %d3,%d4
    beq.s   7f
    move.l  %a0,%d0
    beq.s   60f
    andi.w  #0xFF,%d4               | in the tick: each set bit, lowest first, straight
    move.w  %d6,%d2                 | into the buffer
    lsl.w   #3,%d2
    move.w  %d6,%d3                 | the part, (byte * 8 + bit) >> 8 (d3, the valid
    lsr.w   #5,%d3                  | bits, is loaded again for the next byte)
    moveq   #0,%d5
65: move.b  lowbit(%pc,%d4.w),%d5
    bclr    %d5,%d4
    move.w  %d2,%d1
    or.w    %d5,%d1                 | the register: byte * 8 + bit
    move.b  %d3,(%a0)+
    move.b  %d1,(%a0)+
    move.b  (%a2,%d1.w),(%a0)+
    cmpa.l  #YMQ_END,%a0
    bcs.s   66f
    move.l  %a0,YMQ_P
    bsr.w   ym_flush
    movea.l YMQ_P,%a0
66: tst.b   %d4
    bne.s   65b
    bra.s   7f
60: moveq   #-1,%d5
6:  addq.w  #1,%d5
    btst    %d5,%d4
    beq.s   6b
    bclr    %d5,%d4
    bsr.w   sendv
    tst.b   %d4
    bne.s   6b
7:  addq.w  #1,%d6
    dbf     %d7,3b
    cmpi.w  #64,%d6
    bcs.w   1b
    bra.w   scan_end
lowbit:                             | the lowest set bit of each byte value
    .byte   0
    .irp    v, 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47,48,49,50,51,52,53,54,55,56,57,58,59,60,61,62,63,64,65,66,67,68,69,70,71,72,73,74,75,76,77,78,79,80,81,82,83,84,85,86,87,88,89,90,91,92,93,94,95,96,97,98,99,100,101,102,103,104,105,106,107,108,109,110,111,112,113,114,115,116,117,118,119,120,121,122,123,124,125,126,127,128,129,130,131,132,133,134,135,136,137,138,139,140,141,142,143,144,145,146,147,148,149,150,151,152,153,154,155,156,157,158,159,160,161,162,163,164,165,166,167,168,169,170,171,172,173,174,175,176,177,178,179,180,181,182,183,184,185,186,187,188,189,190,191,192,193,194,195,196,197,198,199,200,201,202,203,204,205,206,207,208,209,210,211,212,213,214,215,216,217,218,219,220,221,222,223,224,225,226,227,228,229,230,231,232,233,234,235,236,237,238,239,240,241,242,243,244,245,246,247,248,249,250,251,252,253,254,255
    .byte   -(((\v & 1) == 0) + ((\v & 3) == 0) + ((\v & 7) == 0) + ((\v & 15) == 0) + ((\v & 31) == 0) + ((\v & 63) == 0) + ((\v & 127) == 0))
    .endr
    .even

sendc:
    btst    %d5,%d3
    beq.s   9f
sendv:                              | id = byte * 8 + bit
    move.w  %d6,%d1
    lsl.w   #3,%d1
    or.w    %d5,%d1
    move.l  %a0,%d0
    beq.s   8f
    move.w  %d1,%d0                 | in the tick (always, from $11CAB8): ym_q's buffering inline
    lsr.w   #8,%d0
    move.b  %d0,(%a0)+
    move.b  %d1,(%a0)+
    move.b  (%a2,%d1.w),(%a0)+
    cmpa.l  #YMQ_END,%a0
    bcc.s   7f
    rts
7:  move.l  %a0,YMQ_P
    bsr.w   ym_flush
    movea.l YMQ_P,%a0
    rts
8:  moveq   #0,%d2
    move.b  (%a2,%d1.w),%d2
    move.w  %d1,%d0
    lsr.w   #8,%d0
    andi.w  #0xFF,%d1
    jmp     0x11CB5C
9:  rts
scan_end:
    move.l  %a0,%d0
    beq.s   1f
    move.l  %a0,YMQ_P
1:  jmp     0x11CB28

| ---------------------------------------------------------------------------
| terrain.c's column() and row(): the collision ring's cells as the arcade
| writes them, one column or row of up to 32 cells at each 16 px camera
| step. The C took ~23 lines for one (~350 cycles a cell); these write the
| same cells with the same values in the same order (the screen looked up
| at the first cell and every 16th, the 2 x 2 block at the first and every
| other one, as there). Stack arguments, as from C:
| void ter_col(long c, long tcy, map, scr, blk, base) / ter_row(s32 r, s32 tcx, ...)
| (the world tables are static in terrain.c, so it passes them).
    .global ter_col, ter_row
ter_col:
    movem.l %d2-%d7/%a2-%a6,-(%sp)
    move.w  50(%sp),%d6             | c
    move.w  54(%sp),%d1             | tcy
    bsr.w   ter_span                | d1 = first row, d7 = cells - 1; none: N set
    bmi.w   9f
    movea.l 56(%sp),%a3
    move.w  %d6,%d0
    lsr.w   #4,%d0
    andi.w  #31,%d0
    adda.w  %d0,%a3                 | w_map + screen column
    move.w  %d6,%d5
    lsr.w   #1,%d5
    andi.w  #7,%d5
    lsl.w   #3,%d5                  | the column's 8 blocks in a screen
    move.w  %d6,%d4
    andi.w  #1,%d4
    add.w   %d4,%d4                 | the block's column: tiles + 0 or + 2
    lea     0xFF0000,%a5
    move.w  %d6,%d0
    andi.w  #31,%d0
    lsl.w   #5,%d0
    adda.w  %d0,%a5                 | the ring's column
    lea     1024(%a5),%a2           | and its attributes
    movea.l 60(%sp),%a4             | w_scr
    movea.l 64(%sp),%a6             | w_blk
    bra.s   3f
2:  move.w  %d1,%d0
    andi.w  #15,%d0
    beq.s   3f
    btst    #0,%d1
    bne.s   5f
    bra.s   4f
3:  move.w  %d1,%d0                 | the screen
    lsr.w   #4,%d0
    andi.w  #15,%d0
    lsl.w   #5,%d0
    moveq   #0,%d2
    move.b  0(%a3,%d0.w),%d2
    move.w  %d2,%d0
    lsl.w   #6,%d0
    add.w   %d5,%d0
    lea     0(%a4,%d0.w),%a1        | w_scr + sid * 64 + column * 8
    add.w   %d2,%d2
    movea.l 68(%sp),%a0
    move.w  0(%a0,%d2.w),%d3
    add.w   %d4,%d3                 | w_base[sid] + column & 1 * 2
4:  move.w  %d1,%d0                 | the block
    lsr.w   #1,%d0
    andi.w  #7,%d0
    moveq   #0,%d2
    move.b  0(%a1,%d0.w),%d2
    lsl.w   #3,%d2
    add.w   %d3,%d2
    lea     0(%a6,%d2.w),%a0
5:  move.w  %d1,%d0                 | the cell
    eori.w  #15,%d0
    andi.w  #31,%d0
    move.w  %d1,%d2
    andi.w  #1,%d2
    move.b  0(%a0,%d2.w),0(%a5,%d0.w)
    move.b  4(%a0,%d2.w),0(%a2,%d0.w)
    addq.w  #1,%d1
    dbf     %d7,2b
9:  movem.l (%sp)+,%d2-%d7/%a2-%a6
    rts

| d1 = the camera's cell (row for a column write, column for a row write):
| d1 = d1 - 8, d7 = min(d1 + 23, (d1 & ~15) + 31) - (d1 - 8), N set if < 0
ter_span:
    move.w  %d1,%d7
    addi.w  #23,%d7
    move.w  %d1,%d0
    andi.w  #-16,%d0
    addi.w  #31,%d0
    cmp.w   %d0,%d7
    ble.s   1f
    move.w  %d0,%d7
1:  subq.w  #8,%d1
    sub.w   %d1,%d7
    rts

ter_row:
    movem.l %d2-%d7/%a2-%a6,-(%sp)
    move.w  50(%sp),%d6             | r
    move.w  54(%sp),%d1             | tcx
    bsr.w   ter_span                | d1 = first column, d7 = cells - 1
    bmi.w   9f
    movea.l 56(%sp),%a3
    move.w  %d6,%d0
    lsr.w   #4,%d0
    andi.w  #15,%d0
    lsl.w   #5,%d0
    adda.w  %d0,%a3                 | w_map + screen row
    move.w  %d6,%d5
    lsr.w   #1,%d5
    andi.w  #7,%d5                  | the row's block in each block column
    move.w  %d6,%d4
    andi.w  #1,%d4                  | the block's row: tiles + 0 or + 1
    lea     0xFF0000,%a5
    move.w  %d6,%d0
    eori.w  #15,%d0
    andi.w  #31,%d0
    adda.w  %d0,%a5                 | the ring's row
    lea     1024(%a5),%a2
    movea.l 60(%sp),%a4
    movea.l 64(%sp),%a6
    bra.s   3f
2:  move.w  %d1,%d0
    andi.w  #15,%d0
    beq.s   3f
    btst    #0,%d1
    bne.s   5f
    bra.s   4f
3:  move.w  %d1,%d0                 | the screen
    lsr.w   #4,%d0
    andi.w  #31,%d0
    moveq   #0,%d2
    move.b  0(%a3,%d0.w),%d2
    move.w  %d2,%d0
    lsl.w   #6,%d0
    add.w   %d5,%d0
    lea     0(%a4,%d0.w),%a1        | w_scr + sid * 64 + row's block
    add.w   %d2,%d2
    movea.l 68(%sp),%a0
    move.w  0(%a0,%d2.w),%d3
    add.w   %d4,%d3                 | w_base[sid] + row & 1
4:  move.w  %d1,%d0                 | the block
    lsr.w   #1,%d0
    andi.w  #7,%d0
    lsl.w   #3,%d0
    moveq   #0,%d2
    move.b  0(%a1,%d0.w),%d2
    lsl.w   #3,%d2
    add.w   %d3,%d2
    lea     0(%a6,%d2.w),%a0
5:  move.w  %d1,%d0                 | the cell
    andi.w  #31,%d0
    lsl.w   #5,%d0
    move.w  %d1,%d2
    andi.w  #1,%d2
    add.w   %d2,%d2
    move.b  0(%a0,%d2.w),0(%a5,%d0.w)
    move.b  4(%a0,%d2.w),0(%a2,%d0.w)
    addq.w  #1,%d1
    dbf     %d7,2b
9:  movem.l (%sp)+,%d2-%d7/%a2-%a6
    rts

| ---------------------------------------------------------------------------
| The sequencer's register writes ($11C8B4, each of the four music/effect
| groups; a stream entry is (part, register, value)). $11C8FC: `jmp
| seq_writes` over `moveq #0,d0` / `move.b (a1)+,d0` / `moveq #0,d1`. Each
| entry saved d3-d5/a0, called the cache update ($11C990 for group 0: the
| value cached at $FF8410 and its valid bit at $FF8610; $11C9DC for the
| others: the register's restore request at $FF8650; $28, key on, through
| $11CA20 into $FF8690/$FF8698; $2A and $2B left alone), restored them, went
| through ym_q into the buffer and counted the write at $FF83EC. Now one loop
| does that with the cache's common case inline ($28 still calls the
| original). The registers at the end are the loop's: d0-d2 the last entry,
| d3 = $FFFF, d4 and a0 as they were. Outside the tick (no buffer) the
| original loop runs.
    .global seq_writes
seq_writes:
    cmpi.w  #0x594D,YMQ_ON
    beq.s   1f
0:  moveq   #0,%d0                  | the original loop, as it was
    move.b  (%a1)+,%d0
    moveq   #0,%d1
    move.b  (%a1)+,%d1
    moveq   #0,%d2
    move.b  (%a1)+,%d2
    movem.l %d3-%d5/%a0,-(%sp)
    tst.w   %d5
    bne.s   2f
    jsr     0x11C990
    bra.s   3f
2:  jsr     0x11C9DC
3:  movem.l (%sp)+,%d3-%d5/%a0
    jsr     0x11CB5C
    addq.l  #1,0xFF83EC
    dbf     %d3,0b
    jmp     0x11C92C
1:  movem.l %d4/%d6/%a0/%a2-%a3,-(%sp)
    move.w  %d3,-(%sp)              | entries - 1, for $FF83EC at the end
    movea.l YMQ_P,%a3
    lea     0xFF8650,%a0            | group 1-3: the restore requests
    tst.w   %d5
    bne.s   12f
    lea     0xFF8410,%a0            | group 0: the cached values
12: lea     0xFF8610,%a2            | ... and their valid bits
4:  moveq   #0,%d0
    move.b  (%a1)+,%d0
    moveq   #0,%d1
    move.b  (%a1)+,%d1
    moveq   #0,%d2
    move.b  (%a1)+,%d2
    move.b  %d1,%d6
    subi.b  #0x28,%d6
    cmpi.b  #3,%d6
    bls.s   10f                     | $28-$2B
11: move.w  %d0,%d6
    lsl.w   #8,%d6
    move.b  %d1,%d6                 | part * 256 + register
    move.w  %d6,%d4
    lsr.w   #3,%d4
    tst.w   %d5
    bne.s   5f
    move.b  %d2,(%a0,%d6.w)
    bset    %d6,(%a2,%d4.w)         | bit d6 & 7 (a bset on memory takes it mod 8)
    bra.s   6f
5:  bset    %d6,(%a0,%d4.w)
6:  move.b  %d0,(%a3)+
    move.b  %d1,(%a3)+
    move.b  %d2,(%a3)+
    cmpa.l  #YMQ_END,%a3
    bcs.s   7f
    move.l  %a3,YMQ_P
    bsr.w   ym_flush
    movea.l YMQ_P,%a3
7:  dbf     %d3,4b
    moveq   #1,%d6
    add.w   (%sp)+,%d6
    add.l   %d6,0xFF83EC            | one count a write
    move.l  %a3,YMQ_P
    movem.l (%sp)+,%d4/%d6/%a0/%a2-%a3
    jmp     0x11C92C
10: subq.b  #1,%d6
    beq.s   11b                     | $29: an ordinary register
    bcc.s   6b                      | $2A, $2B: not cached
8:  movem.l %d3-%d5/%a0,-(%sp)      | $28, key on: the original's
    tst.w   %d5
    bne.s   9f
    jsr     0x11C990
    movem.l (%sp)+,%d3-%d5/%a0
    bra.s   6b
9:  jsr     0x11C9DC
    movem.l (%sp)+,%d3-%d5/%a0
    bra.s   6b

| ---------------------------------------------------------------------------
| Stages 2-6: the two 30-slot passes over the $FFE000 objects (in stage 2 all
| 30 are live, and most of them wait off the screen: state 1, step 1, the
| handler only testing whether they have come within 64 px of the view).
| $9B52 (`jmp obj_pass1`): each slot with no kind (+10) and type 2 or 3 went
| through $C2182's chain of compares to $C2214 and the test at $C2318; that
| case is done here, the step set to 2 when it is on the screen, as there.
| Every other slot runs the original's body (copied below, the same calls
| with the same registers). The slot number + 1 the original kept in
| $FFCE05 is stored before every call and, after the loop, set to 1 (its
| last value) as before. d0-d3 come back as the last slot left them, which
| may differ from the original's; nothing after the pass reads them.
    .global obj_pass1, obj_pass2
obj_pass1:
    movem.l %d4-%d7/%a0/%a3-%a6,-(%sp)
    cmpi.w  #2,0xFFCD78
    beq.w   9f
    lea     0xFFCE00,%a3
    move.w  0xFF9100,(%a3)
    move.w  0xFF9102,2(%a3)
    move.b  0xFFA206,4(%a3)
    move.b  0xFFC328,22(%a3)
    move.l  0xFF9000,%d0
    lsr.l   #8,%d0
    move.w  %d0,6(%a3)
    move.w  0xFF9004,8(%a3)
    lea     0xFFE000,%a4
    lea     0xFFB400,%a5
    lea     0xFF9500,%a6
    moveq   #29,%d7
1:  tst.b   4(%a4)
    beq.s   8f
    tst.b   10(%a4)
    bne.s   20f
    move.b  4(%a3),%d0
    add.b   %d7,%d0
    andi.b  #15,%d0
    beq.s   30f                     | the slot's 16th update: the original's
    move.b  6(%a4),%d0
    subq.b  #2,%d0
    cmpi.b  #1,%d0
    bhi.s   30f                     | type 0, 1 or over 3
    cmpi.b  #1,7(%a4)
    bne.s   30f
    cmpi.b  #1,8(%a4)
    bne.s   30f
    move.w  (%a4),%d0               | $C2318: within 64 px of the view?
    sub.w   (%a3),%d0
    addi.w  #64,%d0
    cmpi.w  #384,%d0
    bhi.s   8f
    move.w  2(%a4),%d0
    sub.w   2(%a3),%d0
    addi.w  #64,%d0
    cmpi.w  #384,%d0
    bhi.s   8f
    addq.b  #1,8(%a4)
8:  adda.w  #48,%a4
    dbf     %d7,1b
    move.b  #1,5(%a3)
9:  movem.l (%sp)+,%d4-%d7/%a0/%a3-%a6
    rts
20: cmpi.b  #4,10(%a4)
    beq.s   8b
    cmpi.b  #3,10(%a4)
    beq.s   8b
21: move.w  %d7,%d0
    addq.w  #1,%d0
    move.b  %d0,5(%a3)
    jmp     0x9C2C                  | the original's fault
30: move.w  %d7,%d0                 | $9BAE-$9C1E
    addq.w  #1,%d0
    move.b  %d0,5(%a3)
    move.w  %d7,%d0
    add.b   4(%a3),%d0
    andi.w  #15,%d0
    bne.s   31f
    move.w  (%a3),%d0
    move.w  2(%a3),%d1
    moveq   #0,%d2
    move.b  25(%a4),%d2
    cmpi.w  #11,%d2
    bcc.s   21b
    lsl.w   #3,%d2
    move.l  %a3,-(%sp)
    lea     0x4E23C,%a3
    adda.w  %d2,%a3
    jsr     0xBD9E
    movea.l (%sp)+,%a3
31: cmpi.b  #2,6(%a4)
    bcc.s   32f
    jsr     0xC2E8E
    bra.s   8b
32: jsr     0xC2182
    bra.w   8b

| $9D66 (`jmp obj_pass2`): the slots of kind 3 and 4. A kind 4 slot of type
| 0-3 in state 1, step 1 went through $9E38's compares to the test at $9F78;
| done here (step 2 when on the screen). Its +32 is cleared first and, if its
| +30 is set, the scroll part after the handler ($9DDE) runs as before. Other
| slots run the original's body, copied. All registers come back as before
| (the original saved d0-a4).
obj_pass2:
    movem.l %d0-%a4,-(%sp)
    lea     0xFFB140,%a3
    move.w  0xFF9100,(%a3)
    move.w  0xFF9102,2(%a3)
    lea     0xFFE000,%a4
    moveq   #29,%d7
1:  tst.b   4(%a4)
    beq.w   8f
    move.b  10(%a4),%d0
    subq.b  #3,%d0
    cmpi.b  #1,%d0
    bhi.w   8f                      | not kind 3 or 4
    clr.l   32(%a4)
    move.w  %d7,%d0
    add.b   0xFFA206,%d0
    andi.w  #15,%d0
    beq.s   30f
    cmpi.b  #4,10(%a4)
    bne.s   31f                     | kind 3 ($9FA0): the original's
    cmpi.b  #3,6(%a4)
    bhi.s   31f
    cmpi.b  #1,7(%a4)
    bne.s   31f
    cmpi.b  #1,8(%a4)
    bne.s   31f
    move.w  (%a4),%d0               | $9F78
    sub.w   (%a3),%d0
    addi.w  #64,%d0
    cmpi.w  #384,%d0
    bhi.s   40f
    move.w  2(%a4),%d0
    sub.w   2(%a3),%d0
    addi.w  #64,%d0
    cmpi.w  #384,%d0
    bhi.s   40f
    move.b  #2,8(%a4)
    bra.s   40f
30: move.l  %a3,-(%sp)              | $9DB2-$9DCA
    lea     0x27EBC,%a3
    move.w  0xFF9100,%d0
    move.w  0xFF9102,%d1
    jsr     0xBD9E
    movea.l (%sp)+,%a3
31: cmpi.b  #3,10(%a4)              | $9DCC-$9DDE
    beq.s   32f
    jsr     0x9E38
    bra.s   40f
32: jsr     0x9FA0
40: tst.w   30(%a4)                 | $9DDE-$9E1C
    beq.s   8f
    move.w  32(%a4),%d0
    ext.l   %d0
    add.l   %d0,0xFF9000
    andi.l  #0xFFFFFF,0xFF9000
    jsr     0x3892A8
    bne.s   8f
    move.w  34(%a4),%d0
    ext.l   %d0
    add.l   %d0,0xFF9400
    andi.l  #0xFFFFFF,0xFF9400
8:  adda.w  #48,%a4
    dbf     %d7,1b
    move.l  0xFF9400,%d0
    lsr.l   #8,%d0
    move.w  %d0,0xFF9004
    movem.l (%sp)+,%d0-%a4
    rts

| $106D10 (`jmp obj_pass3`): stage 3's copy of $9B52, with kinds 1 (type
| 3: $106276) and 5 ($106A66, its 4-update phase) as well. The kind 0 slots
| of type 2-3 waiting off the screen take obj_pass1's inline test; the rest
| run the original's body (copied; $106DFC, the 16th-update call, is called
| as before). $FFCE05 and d0-d3 as in obj_pass1.
    .global obj_pass3
obj_pass3:
    movem.l %d4-%d7/%a0/%a3-%a6,-(%sp)
    cmpi.w  #2,0xFFCD78
    beq.w   9f
    lea     0xFFCE00,%a3
    move.w  0xFF9100,(%a3)
    move.w  0xFF9102,2(%a3)
    move.b  0xFFA206,4(%a3)
    move.b  0xFFC328,22(%a3)
    move.l  0xFF9000,%d0
    lsr.l   #8,%d0
    move.w  %d0,6(%a3)
    move.w  0xFF9004,8(%a3)
    lea     0xFFE000,%a4
    lea     0xFFB400,%a5
    lea     0xFF9500,%a6
    moveq   #29,%d7
1:  tst.b   4(%a4)
    beq.s   8f
    tst.b   10(%a4)
    bne.s   20f
    move.b  4(%a3),%d0
    add.b   %d7,%d0
    andi.b  #15,%d0
    beq.w   30f
    move.b  6(%a4),%d0
    subq.b  #2,%d0
    cmpi.b  #1,%d0
    bhi.w   30f
    cmpi.b  #1,7(%a4)
    bne.w   30f
    cmpi.b  #1,8(%a4)
    bne.w   30f
    move.w  (%a4),%d0               | $C2318
    sub.w   (%a3),%d0
    addi.w  #64,%d0
    cmpi.w  #384,%d0
    bhi.s   8f
    move.w  2(%a4),%d0
    sub.w   2(%a3),%d0
    addi.w  #64,%d0
    cmpi.w  #384,%d0
    bhi.s   8f
    addq.b  #1,8(%a4)
8:  adda.w  #48,%a4
    dbf     %d7,1b
    move.b  #1,5(%a3)
9:  movem.l (%sp)+,%d4-%d7/%a0/%a3-%a6
    rts
20: bsr.w   50f                     | $FFCE05
    cmpi.b  #5,10(%a4)
    beq.s   40f
    cmpi.b  #1,10(%a4)
    bne.s   21f
    cmpi.b  #3,6(%a4)
    bne.s   21f
    move.w  %d7,%d0                 | $106DC4
    add.b   4(%a3),%d0
    andi.w  #15,%d0
    bne.s   22f
    jsr     0x106DFC
22: jsr     0x106276
    bra.s   8b
21: jmp     0x106E26                | the original's fault
40: move.w  %d7,%d0                 | $106DDA
    add.b   4(%a3),%d0
    andi.w  #3,%d0
    bne.s   41f
    jsr     0x106DFC
41: jsr     0x106A66
    bra.s   8b
30: bsr.s   50f                     | $106D88
    move.w  %d7,%d0
    add.b   4(%a3),%d0
    andi.w  #15,%d0
    bne.s   31f
    jsr     0x106DFC
31: cmpi.b  #2,6(%a4)
    bcc.s   32f
    jsr     0xC2E8E
    bra.w   8b
32: jsr     0xC2182
    bra.w   8b
50: move.w  %d7,%d0
    addq.w  #1,%d0
    move.b  %d0,5(%a3)
    rts

| ---------------------------------------------------------------------------
| $11CA40 (`jmp ch6_req`; from $11C882, a sample's start): channel 6's
| restore requests. The original set them one `bset` at a time over its 28
| registers ($132-$19E every 4th, then $1A2/$1A6/$1B2/$1B6) and set $FF869D;
| that is bits 2 and 6 of request bytes $26-$34 and $36. The same bytes ORed
| at once; no register changes (the original restored d0-d2/a0).
    .global ch6_req
ch6_req:
    ori.l   #0x44444444,0xFF8676
    ori.l   #0x44444444,0xFF867A
    ori.l   #0x44444444,0xFF867E
    ori.w   #0x4444,0xFF8682
    ori.b   #0x44,0xFF8684
    ori.b   #0x44,0xFF8686
    move.b  #1,0xFF869D
    rts

| $111248 (`jmp obj_pass6`): stage 6's copy of $9B52, inline in its enemy pass
| ($1111F6, which saved the registers and restores them at $1112DC). Only kind
| 0 slots (any other: the fault at $1113B2); type 2-3 slots waiting off the
| screen take obj_pass1's inline test, the rest run the original's body
| ($1112E2 the 16th-update call). $FFCE05 and d0-d3 as in obj_pass1.
    .global obj_pass6
obj_pass6:
    lea     0xFFCE00,%a3
    move.w  0xFF9100,(%a3)
    move.w  0xFF9102,2(%a3)
    move.b  0xFFA206,4(%a3)
    move.b  0xFFC328,22(%a3)
    move.l  0xFF9000,%d0
    lsr.l   #8,%d0
    move.w  %d0,6(%a3)
    move.l  0xFF9400,%d0
    lsr.l   #8,%d0
    move.w  %d0,8(%a3)
    lea     0xFFE000,%a4
    lea     0xFFB400,%a5
    lea     0xFF9500,%a6
    moveq   #29,%d7
1:  tst.b   4(%a4)
    beq.s   8f
    tst.b   10(%a4)
    bne.s   20f
    move.b  4(%a3),%d0
    add.b   %d7,%d0
    andi.b  #15,%d0
    beq.s   30f
    move.b  6(%a4),%d0
    subq.b  #2,%d0
    cmpi.b  #1,%d0
    bhi.s   30f
    cmpi.b  #1,7(%a4)
    bne.s   30f
    cmpi.b  #1,8(%a4)
    bne.s   30f
    move.w  (%a4),%d0               | $C2318
    sub.w   (%a3),%d0
    addi.w  #64,%d0
    cmpi.w  #384,%d0
    bhi.s   8f
    move.w  2(%a4),%d0
    sub.w   2(%a3),%d0
    addi.w  #64,%d0
    cmpi.w  #384,%d0
    bhi.s   8f
    addq.b  #1,8(%a4)
8:  adda.w  #48,%a4
    dbf     %d7,1b
    move.b  #1,5(%a3)
    jmp     0x1112DC
20: move.w  %d7,%d0
    addq.w  #1,%d0
    move.b  %d0,5(%a3)
    jmp     0x1113B2                | the original's fault
30: move.w  %d7,%d0                 | $111298-$1112D4
    addq.w  #1,%d0
    move.b  %d0,5(%a3)
    move.w  %d7,%d0
    add.b   4(%a3),%d0
    andi.w  #15,%d0
    bne.s   31f
    jsr     0x1112E2
31: cmpi.b  #2,6(%a4)
    bcc.s   32f
    jsr     0xC2E8E
    bra.s   8b
32: jsr     0xC2182
    bra.s   8b
