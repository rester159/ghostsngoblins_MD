"""Equivalence of the collision ring writers (terrain.c ter_update / ter_fill) in two builds: from
one RAM dump, random cameras (the ring's last camera cell tcx/tcy and the new camera $FF9100/
$FF9102, steps of 0-5 cells each way, snaps, cells near 0 and past the world's 512 x 256), each
build's ter_update run in Unicorn; the whole of RAM must match after every call.

usage: test_terrain.py <rom A> <sym A> <rom B> <sym B> <ram dump> [cases]
"""
import random
import struct
import sys
from unicorn import Uc, UC_ARCH_M68K, UC_MODE_BIG_ENDIAN
from unicorn.m68k_const import UC_M68K_REG_A7, UC_M68K_REG_SR, UC_CPU_M68K_M68000


def syms(path):
    d = {}
    for l in open(path):
        p = l.split()
        if len(p) == 3:
            d[p[2]] = int(p[0], 16)
    return d


def machine(rom, ram):
    uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
    uc.ctl_set_cpu_model(UC_CPU_M68K_M68000)
    uc.mem_map(0, 0x400000); uc.mem_write(0, rom)
    uc.mem_map(0xFF0000, 0x10000); uc.mem_write(0xFF0000, ram)
    return uc


def call(uc, addr):
    uc.reg_write(UC_M68K_REG_SR, 0x2700)
    uc.mem_write(0xFFFE00, struct.pack('>I', 0x3FFFF0))
    uc.reg_write(UC_M68K_REG_A7, 0xFFFE00)
    uc.emu_start(addr, 0x3FFFF0, count=2_000_000)


ra, sa, rb, sb = open(sys.argv[1], 'rb').read(), syms(sys.argv[2]), open(sys.argv[3], 'rb').read(), syms(sys.argv[4])
assert sa['tcx'] == sb['tcx'] and sa['tcy'] == sb['tcy'], 'ring camera variables moved'
raw = open(sys.argv[5], 'rb').read()
ram = bytes(raw[i ^ 1] for i in range(len(raw)))
N = int(sys.argv[6]) if len(sys.argv) > 6 else 300
a, b = machine(ra, ram), machine(rb, ram)
rng = random.Random(5)
bad = 0
for case in range(N):
    tx = rng.choice([rng.randrange(0, 8), rng.randrange(0, 600), rng.randrange(500, 4096)])
    ty = rng.choice([rng.randrange(0, 8), rng.randrange(0, 300), rng.randrange(240, 4096)])
    if rng.random() < 0.1:
        cx, cy = rng.randrange(0, 4096), rng.randrange(0, 4096)          # a snap: ter_fill
    else:
        cx = max(0, tx + rng.randrange(-5, 6)); cy = max(0, ty + rng.randrange(-5, 6))
    st = struct.pack('>hh', ty, tx)
    cam = struct.pack('>HH', (cx * 16 + rng.randrange(16)) & 0xFFFF, (cy * 16 + rng.randrange(16)) & 0xFFFF)
    for uc in (a, b):
        uc.mem_write(sa['tcy'], st)
        uc.mem_write(0xFF9100, cam)
    call(a, sa['ter_update']); call(b, sb['ter_update'])
    ma, mb = bytes(a.mem_read(0xFF0000, 0xFC00)), bytes(b.mem_read(0xFF0000, 0xFC00))
    if ma != mb:
        bad += 1
        d = [hex(0xFF0000 + i) for i in range(len(ma)) if ma[i] != mb[i]]
        if bad <= 3:
            print('case %d (tcx %d tcy %d -> cam cell %d,%d): %d bytes differ, %s' % (case, tx, ty, cx, cy, len(d), d[:6]))
        b.mem_write(0xFF0000, ma)
print('%d cases, %d differ' % (N, bad))
sys.exit(1 if bad else 0)
