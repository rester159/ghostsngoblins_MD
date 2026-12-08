"""A/B equivalence of two ROM builds over whole game updates: from each RAM
snapshot, run `iterations` updates of a stage loop in Unicorn on build A and
on build B with the same seeded random input on both pads; the RAM (stack
scratch above $FFFC00 excluded) and the VDP writes must match after every
update. Use it to check that an optimisation changes nothing but speed.

usage: test_ab.py <rom A> <rom B> <loop start hex> <loop end hex> <ram dump>... [-n iterations]
         (start = end: an update runs from that address until it comes back to it, e.g. a stage 3-6
          loop's `jsr $113E5E`)
         [-pa ADDR=VAL] [-pb ADDR=VAL]   poke a word into A's / B's RAM first (VAL hex, or @ADDR to
                                         copy that word of the snapshot); repeatable
         [-x START-END]                  RAM range (hex, end exclusive) left out of the comparison
         [--novdp]                       don't compare VDP writes
         [--vbl]                         advance the VBlank counter ($FF7DFC) by one before each
                                         update (the passes that alternate by frame take both halves)
         [--z80]                         the Z80 drains the sound driver's YM ring at once (a read of its
                                         read index $A01001 finds the write index $A01000), and the
                                         bytes queued in the ring ($A01200-$A014FF) must match too
         [--dmadata]                     compare a DMA from 68000 memory by the words it transfers
                                         instead of its source address (for builds whose patch code
                                         moved the constant data it uploads)
         [--vdpmem]                      compare the VDP's memory (VRAM, CRAM, VSRAM) and registers after
                                         each update instead of the order of the writes (for builds that
                                         move an upload within the update; DMA from 68000 memory, fills
                                         and copies are carried out, VRAM reads answered; the DMA length and source registers
                                         are left out)
"""
import random
import sys
from unicorn import Uc, UC_ARCH_M68K, UC_MODE_BIG_ENDIAN, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_HOOK_CODE, UC_MEM_WRITE, UcError
from unicorn.m68k_const import UC_M68K_REG_A7, UC_M68K_REG_SR, UC_M68K_REG_PC, UC_CPU_M68K_M68000

args = sys.argv[1:]
N = 20
if '-n' in args:
    i = args.index('-n'); N = int(args[i + 1]); del args[i:i + 2]
POKES = {'-pa': [], '-pb': []}
EXCL = []
NOVDP = '--novdp' in args
if NOVDP:
    args.remove('--novdp')
VBL = '--vbl' in args
if VBL:
    args.remove('--vbl')
Z80 = '--z80' in args
if Z80:
    args.remove('--z80')
DMADATA = '--dmadata' in args
if DMADATA:
    args.remove('--dmadata')
VDPMEM = '--vdpmem' in args
if VDPMEM:
    args.remove('--vdpmem')
for flag in ('-pa', '-pb', '-x'):
    while flag in args:
        i = args.index(flag); v = args[i + 1]; del args[i:i + 2]
        if flag == '-x':
            a, b = v.split('-'); EXCL.append((int(a, 16) - 0xFF0000, int(b, 16) - 0xFF0000))
        else:
            a, b = v.split('='); POKES[flag].append((int(a, 16) - 0xFF0000, b))
rom_a, rom_b = open(args[0], 'rb').read(), open(args[1], 'rb').read()
START, END = int(args[2], 16), int(args[3], 16)


class Machine:
    def __init__(self, rom, ram):
        self.uc = uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
        uc.ctl_set_cpu_model(UC_CPU_M68K_M68000)
        uc.mem_map(0, 0x400000); uc.mem_write(0, rom)
        uc.mem_map(0xFF0000, 0x10000); uc.mem_write(0xFF0000, ram)
        uc.mem_map(0xA00000, 0x20000); uc.mem_map(0xC00000, 0x10000)
        self.vdp, self.th, self.vb, self.pads, self.z80 = [], {}, [8], {}, []
        uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.mem)
        if START == END:
            self.hits = 0
            def back(uc, addr, size, _):
                self.hits += 1
                if self.hits > 1:
                    uc.emu_stop()
            uc.hook_add(UC_HOOK_CODE, back, begin=START, end=START)

    def mem(self, uc, kind, addr, size, value, _):
        if kind == UC_MEM_WRITE:
            if VDPMEM and 0xC00000 <= addr < 0xC00008:
                v = value & (0xFFFFFFFF if size == 4 else 0xFFFF)
                for w in ((v >> 16, v & 0xFFFF) if size == 4 else (v,)):
                    self.vm_word(uc, addr & ~3, w)
                return
            if DMADATA and addr in (0xC00004, 0xC00006):
                v = value & (0xFFFFFFFF if size == 4 else 0xFFFF)
                for w in ((v >> 16, v & 0xFFFF) if size == 4 else (v,)):
                    self.ctrl_word(uc, addr, w)
                return
            if 0xC00000 <= addr < 0xC00010:
                self.vdp.append((addr, size, value))
            if addr in (0xA10003, 0xA10005):
                self.th[addr] = value & 0x40
            if Z80 and 0xA01200 <= addr < 0xA01500:
                self.z80.append(value & 0xFF)
            return
        if VDPMEM and addr == 0xC00000 and hasattr(self, 'vram'):
            self.vpend = None               # a VRAM read (code 0): the word at the address
            a = self.vaddr & 0xFFFE
            uc.mem_write(0xC00000, bytes(self.vram[a:a + 2]) if self.vcode & 0xF == 0 else b'\0\0')
            self.vaddr = (self.vaddr + self.vr[0xF]) & 0xFFFF
            return
        if Z80 and addr == 0xA01001:
            uc.mem_write(0xA01001, bytes(uc.mem_read(0xA01000, 1)))
        if 0xC00004 <= addr < 0xC00008:
            self.vb[0] ^= 8; uc.mem_write(0xC00004, bytes([0x34, self.vb[0]]))
        elif addr in (0xA11100, 0xA11101):
            uc.mem_write(0xA11100, b'\x00\x00')
        elif addr in (0xA10003, 0xA10005):
            hi, lo = self.pads.get(addr, (0x7F, 0x33))
            uc.mem_write(addr, bytes([hi if self.th.get(addr, 0x40) else lo]))

    def vm_word(self, uc, port, w):
        """--vdpmem: one word to the data ($C00000) or control ($C00004) port."""
        if not hasattr(self, 'vram'):
            self.vram, self.cram, self.vsram = bytearray(0x10000), bytearray(128), bytearray(80)
            self.vr, self.vpend, self.vcode, self.vaddr, self.vfill = [0] * 24, None, 0, 0, False
            self.vr[1], self.vr[0xF] = 0x74, 2          # display and DMA on, word steps (as the stage loops leave them)
        r = self.vr
        if port == 0xC00000:
            self.vpend = None
            if self.vfill:
                self.vfill = False
                self.vput(w)
                n = (r[0x14] << 8 | r[0x13]) or 0x10000
                for _ in range(n):
                    self.vram[(self.vaddr ^ 1) & 0xFFFF] = w >> 8
                    self.vaddr = (self.vaddr + r[0xF]) & 0xFFFF
                return
            self.vput(w)
            return
        if self.vpend is None and (w & 0xC000) == 0x8000:
            if (w >> 8) & 0x1F < 24:
                r[(w >> 8) & 0x1F] = w & 0xFF
            return
        if self.vpend is None:
            self.vpend = w
            self.vcode, self.vaddr = (self.vcode & 0x3C) | w >> 14, (self.vaddr & 0xC000) | (w & 0x3FFF)
            return
        first, self.vpend = self.vpend, None
        self.vcode = (first >> 14) | ((w >> 2) & 0x3C)
        self.vaddr = (first & 0x3FFF) | ((w & 3) << 14)
        if not (self.vcode & 0x20 and r[1] & 0x10):
            return
        mode = r[0x17] >> 6
        n = (r[0x14] << 8 | r[0x13]) or 0x10000
        if mode < 2:
            src = ((r[0x17] & 0x7F) << 17 | r[0x16] << 9 | r[0x15] << 1)
            for i in range(n):
                self.vput(int.from_bytes(uc.mem_read((src + 2 * i) & 0xFFFFFF, 2), 'big'))
        elif mode == 2:
            self.vfill = True
        else:
            src = r[0x16] << 8 | r[0x15]
            for i in range(n):
                self.vram[self.vaddr] = self.vram[(src + i) & 0xFFFF]
                self.vaddr = (self.vaddr + r[0xF]) & 0xFFFF

    def vput(self, w):
        c, a = self.vcode & 0xF, self.vaddr
        if c == 1:
            self.vram[a & 0xFFFE], self.vram[(a & 0xFFFE) + 1] = w >> 8, w & 0xFF
        elif c == 3:
            self.cram[a & 0x7E], self.cram[(a & 0x7E) + 1] = w >> 8, w & 0xFF
        elif c == 5 and (a & 0x7E) < 80:
            self.vsram[a & 0x7E], self.vsram[(a & 0x7E) + 1] = w >> 8, w & 0xFF
        self.vaddr = (a + self.vr[0xF]) & 0xFFFF

    def vstate(self):
        # the DMA length and source registers ($13-$17) left out: every DMA sets them
        return (bytes(self.vram), bytes(self.cram), bytes(self.vsram), tuple(self.vr[:0x13])) if hasattr(self, 'vram') else None

    def ctrl_word(self, uc, addr, w):
        """--dmadata: one control-port word; DMA source registers ($95-$97) are kept back and a
        68000-to-VDP DMA is recorded with the words it reads."""
        if not hasattr(self, 'regs'):
            self.regs, self.pend = {}, None
        if self.pend is None and (w & 0xC000) == 0x8000:
            r, val = (w >> 8) & 0x1F, w & 0xFF
            self.regs[r] = val
            if r not in (0x15, 0x16, 0x17):
                self.vdp.append((addr, 2, w))
            return
        if self.pend is None:
            self.pend = w
            return
        first, self.pend = self.pend, None
        g = self.regs.get
        if w & 0x80 and not g(0x17, 0) & 0x80:
            n = (g(0x14, 0) << 8 | g(0x13, 0)) or 0x10000
            src = (g(0x17, 0) & 0x7F) << 17 | g(0x16, 0) << 9 | g(0x15, 0) << 1
            try:
                data = bytes(uc.mem_read(src, 2 * n))
            except UcError:
                data = ('src', src)
            self.vdp.append(('dma', first, w, n, data))
        else:
            self.vdp.append(('cmd', first, w))

    def update(self):
        uc = self.uc
        if VBL:
            c = int.from_bytes(uc.mem_read(0xFF7DFC, 4), 'big')
            uc.mem_write(0xFF7DFC, ((c + 1) & 0xFFFFFFFF).to_bytes(4, 'big'))
        uc.reg_write(UC_M68K_REG_SR, 0x2700); uc.reg_write(UC_M68K_REG_A7, 0xFFFE00)
        try:
            self.hits = 0
            uc.emu_start(START, END if START != END else 0xFFFFFE, count=20_000_000)
        except UcError as e:
            return 'stopped %s at %X' % (e, uc.reg_read(UC_M68K_REG_PC))
        return None

    def state(self):
        m = bytearray(self.uc.mem_read(0xFF0000, 0xFC00))
        for a, b in EXCL:
            m[a:b] = bytes(b - a)
        return bytes(m)


bad = 0
for path in args[4:]:
    raw = open(path, 'rb').read()
    ram = bytes(raw[i ^ 1] for i in range(len(raw)))
    def poked(which):
        m = bytearray(ram)
        for o, v in POKES[which]:
            w = m[int(v[1:], 16) - 0xFF0000:][:2] if v.startswith('@') else int(v, 16).to_bytes(2, 'big')
            m[o:o + 2] = w
        return bytes(m)
    a, b = Machine(rom_a, poked('-pa')), Machine(rom_b, poked('-pb'))
    rng = random.Random(path)
    result = 'identical'
    for it in range(N):
        if it % 8 == 0:
            pads = {}
            for port in (0xA10003, 0xA10005):
                bits = rng.getrandbits(6)
                if bits & 3 == 3: bits &= ~2
                if bits & 12 == 12: bits &= ~8
                pads[port] = (0x7F & ~bits, 0x33 & ~(0x10 if rng.random() < 0.2 else 0) & ~(bits & 3))
            a.pads = b.pads = pads
        ea, eb = a.update(), b.update()
        if ea or eb:
            result = 'A %s / B %s at update %d' % (ea, eb, it) if ea != eb else 'both stopped (%s)' % ea
            bad += ea != eb
            break
        if a.z80 != b.z80:
            result = 'DIFFERENT at update %d: YM ring bytes %d/%d' % (it, len(a.z80), len(b.z80))
            bad += 1
            break
        if VDPMEM and a.vstate() != b.vstate():
            va, vb = a.vstate(), b.vstate()
            what = [n for n, x, y in zip(('VRAM', 'CRAM', 'VSRAM', 'registers'), va or (None,) * 4, vb or (None,) * 4) if x != y]
            if va and vb and va[0] != vb[0]:
                d = [i for i in range(0x10000) if va[0][i] != vb[0][i]]
                what.append('VRAM %X-%X (%d bytes)' % (d[0], d[-1], len(d)))
            if va and vb and va[3] != vb[3]:
                what.append(' '.join('$%X %02X/%02X' % (i, x, y) for i, (x, y) in enumerate(zip(va[3], vb[3])) if x != y))
            result = 'DIFFERENT at update %d: VDP %s' % (it, ', '.join(what))
            bad += 1
            break
        if a.state() != b.state() or (a.vdp != b.vdp and not NOVDP and not VDPMEM):
            diff = [i for i, (x, y) in enumerate(zip(a.state(), b.state())) if x != y]
            result = 'DIFFERENT at update %d: RAM %s, VDP writes %s' % (
                it, ' '.join('%X' % (0xFF0000 + i) for i in diff[:8]), 'same' if a.vdp == b.vdp else 'differ')
            if a.vdp != b.vdp:
                k = next((i for i, (x, y) in enumerate(zip(a.vdp, b.vdp)) if x != y), min(len(a.vdp), len(b.vdp)))
                result += ' (write %d of %d/%d: A %s, B %s)' % (k, len(a.vdp), len(b.vdp),
                                                              [str(w)[:60] for w in a.vdp[k:k + 3]],
                                                              [str(w)[:60] for w in b.vdp[k:k + 3]])
            bad += 1
            break
        a.vdp.clear(); b.vdp.clear(); a.z80.clear(); b.z80.clear()
    print('%s: %s' % (path.rsplit('/', 1)[-1], result))
print('%d snapshot(s) differ' % bad)
sys.exit(1 if bad else 0)
