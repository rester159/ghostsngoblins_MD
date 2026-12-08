"""Real (emulated-hardware) time of every top-level call in a stage loop, for finding what makes an
update long. Not for release.

  call_probe.py make <rom> <out> [start end]   (default $5EE-$948, the stage 1 loop's body)
      Every `jsr abs.l` / `jsr d16(pc)` (and `bsr.w` with BSR=1) in the range becomes `trap #0; dc.w 16k` (+ nop); the trap
      handler at $3F0100 finds the site by k, stamps the time (VBlank count $FF7DFE x 262 + lines since
      VBlank start, from the V counter), calls the routine, stamps again and adds the lines to the
      site's accumulator at $FF3800 + 16k (total, calls, max, this update's; longs). When the
      first site is called, each site's lines of the update before go to $FF3C00 + 4k and that
      update's start frame (low word) to $FF3BFE. Calls of OUTLIER (env, 20) lines or more: (lines, 16k, frame, end V/H)
      in a ring at $FF3D00 (64 x 8 bytes, index $FF3CFE). The callee's returned
      condition codes and every register are kept. Lines are ~6 off near the V counter's second
      pass ($E5-$EA). SKIP=hex,... leaves calls to those targets alone: routines that return
      somewhere else than their caller (glue.s hook_sat_dma skips the caller's scroll writes on a
      held frame) break under the wrapper.
  call_probe.py sites <out>       the site list of a made copy (index, site, target)

Read the accumulators from RAM (tools/re/stall_walk.py CALLS=1 does, per update).
"""
import os
import re
import struct
import subprocess
import sys
import tempfile

BASE = 0x3F0100
ACC = 0xFF3800

ASM = r'''
    .text
    .org 0
trap0:
    move.l  %a0,-(%sp)
    move.l  %d0,-(%sp)
    movea.l 10(%sp),%a0
    move.w  (%a0),%d0
    bne.s   7f
    bsr     snap
7:  lea     tab(%pc),%a0
    adda.w  %d0,%a0
    move.l  8(%a0),10(%sp)
    move.l  %a0,-(%sp)
    bsr.w   now
    move.l  %d0,-(%sp)
    pea     back(%pc)
    move.l  8(%sp),%a0
    move.l  4(%a0),-(%sp)
    move.l  16(%sp),%d0
    move.l  20(%sp),%a0
    rts
back:
    move.w  %sr,-(%sp)
    movem.l %d0-%d1/%a0,-(%sp)
    bsr.w   now
    sub.l   14(%sp),%d0
    move.l  18(%sp),%a0
    movea.l 12(%a0),%a0
    add.l   %d0,(%a0)+
    addq.l  #1,(%a0)+
    cmp.l   (%a0),%d0
    ble.s   3f
    move.l  %d0,(%a0)
3:  add.l   %d0,4(%a0)
    cmpi.l  #OUTLIER,%d0            | OUTLIER (20) lines and more: (lines, site, frame, end V) into a ring
    blt.s   8f
    move.l  %a1,-(%sp)
    lea     0xFF3D00,%a1
    move.w  0xFF3CFE,%d1
    andi.w  #0x1F8,%d1
    move.w  %d0,0(%a1,%d1.w)
    move.w  24(%sp),2(%a1,%d1.w)     | the site's table entry (low word)
    move.w  0xFF7DFE,4(%a1,%d1.w)
    move.w  0xC00008,6(%a1,%d1.w)
    addq.w  #8,0xFF3CFE
    movea.l (%sp)+,%a1
8:
    movem.l (%sp)+,%d0-%d1/%a0
    move.w  (%sp),18(%sp)
    lea     18(%sp),%sp
    rtr
snap:                               | the first site: the update before is over
    movem.l %d0-%d1/%a0-%a1,-(%sp)
    move.l  0xFF3BF8,0xFF3BFC
    move.w  0xFF7DFE,0xFF3BFA
    lea     0xFF380C,%a0
    lea     0xFF3C00,%a1
    move.w  #NSITES-1,%d1
6:  move.l  (%a0),(%a1)+
    clr.l   (%a0)
    lea     16(%a0),%a0
    dbf     %d1,6b
    movem.l (%sp)+,%d0-%d1/%a0-%a1
    rts
now:
    move.l  %d1,-(%sp)
    moveq   #0,%d1
    move.b  0xC00008,%d1
    moveq   #0,%d0
    move.w  0xFF7DFE,%d0
    mulu.w  #262,%d0
    cmpi.w  #224,%d1
    bcs.s   4f
    subi.w  #224,%d1
    bra.s   5f
4:  addi.w  #38,%d1
5:  add.l   %d1,%d0
    move.l  (%sp)+,%d1
    rts
    .align 2
tab:
'''


def sites(rom, a, b):
    with tempfile.NamedTemporaryFile(suffix='.bin', delete=False) as t:
        t.write(rom)
    d = subprocess.check_output(['m68k-elf-objdump', '-D', '-b', 'binary', '-m', 'm68k:68000',
                                 '--start-address=%#x' % a, '--stop-address=%#x' % b, t.name]).decode()
    os.unlink(t.name)
    out = []
    for l in d.splitlines():
        m = re.match(r'\s*([0-9a-f]+):\s+(4eb9|4eba|6100) ', l)
        if not m or (m.group(2) == '6100' and not os.environ.get('BSR')):
            continue
        pc = int(m.group(1), 16)
        if m.group(2) == '4eb9':
            out.append((pc, 6, struct.unpack('>I', rom[pc + 2:pc + 6])[0]))
        else:
            out.append((pc, 4, pc + 2 + struct.unpack('>h', rom[pc + 2:pc + 4])[0]))
    return out


def make(src, dst, a=0x5EE, b=0x948):
    rom = bytearray(open(src, 'rb').read())
    skip = {int(x, 16) for x in os.environ.get('SKIP', '').split(',') if x}
    ss = [x for x in sites(rom, a, b) if x[2] not in skip]
    tab = ''.join('    .long %#x, %#x, %#x, %#x\n' % (pc + 2, tgt, pc + n, ACC + 16 * k)
                  for k, (pc, n, tgt) in enumerate(ss))
    with tempfile.TemporaryDirectory() as d:
        open(d + '/p.s', 'w').write('    .set NSITES, %d\n    .set OUTLIER, %d\n' % (len(ss), int(os.environ.get('OUTLIER', 20))) + ASM + tab)
        subprocess.check_call(['m68k-elf-as', '-m68000', '-o', d + '/p.o', d + '/p.s'])
        subprocess.check_call(['m68k-elf-objcopy', '-O', 'binary', '-j', '.text', d + '/p.o', d + '/p.bin'])
        code = open(d + '/p.bin', 'rb').read()
    assert all(x == 0xFF for x in rom[BASE:BASE + len(code)]), 'probe area in use'
    rom[BASE:BASE + len(code)] = code
    for pc, n, tgt in ss:
        k = ss.index((pc, n, tgt))
        rom[pc:pc + n] = b'\x4e\x40' + struct.pack('>H', 16 * k) + b'\x4e\x71' * ((n - 4) // 2)
    rom[0x80:0x84] = struct.pack('>I', BASE)
    open(dst, 'wb').write(rom)
    open(dst + '.sites', 'w').write(''.join('%d %X %X\n' % (k, pc, tgt) for k, (pc, n, tgt) in enumerate(ss)))
    print('%d sites, handler %d bytes, table at %X' % (len(ss), len(code), BASE + len(code) - 16 * len(ss)))


if __name__ == '__main__':
    if sys.argv[1] == 'make':
        make(sys.argv[2], sys.argv[3], *(int(x, 16) for x in sys.argv[4:6]))
    else:
        print(open(sys.argv[2] + '.sites').read())
