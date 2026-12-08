"""Scroll stalls while walking: frames where the camera moved but the sprites were held.

usage: stall_walk.py <rom> <stage> [frames 1200] [players 0]
  Dev-menu launch of <stage>, then from frame 1400 walk right with a jump every 60 frames (blink
  invincibility poked every 30). Per frame: did an update start (fs_last), did it upload (fs_hold),
  did the camera move. With an update_probe.py copy (`update_probe.py make`) it also prints the
  update start lines ($FF2BF8). Env: OUT (scratch dir, default /tmp/gng_stall), JUMP (frames between
  jumps, default 60), CALLS=1 (a call_probe.py copy) lists each call's mean lines in the
  longest tenth of the updates against the rest, DMAS=1 (a copy with a DMA ring at $FF3000, index $FF2BEC: V, bytes, VRAM, frame) lists the
  DMAs in the active display of the long updates, SAVE (dir for RAM dumps before the longest/median updates), SYM (patch.sym, default src_patch/build/patch.sym).
"""
import os
import subprocess
import sys

H = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(H, '..', 'lockstep'))
rom, stage = sys.argv[1], int(sys.argv[2])
N = int(sys.argv[3]) if len(sys.argv) > 3 else 1200
players = int(sys.argv[4]) if len(sys.argv) > 4 else 0
T0 = 1400
INV_EVERY, INV_VAL = int(os.environ.get('INV_EVERY', 30)), int(os.environ.get('INV_VAL', 60))
INV = not os.environ.get('NOINV')   # blink invincibility poked every 30 frames (NOINV=1: off)
J = int(os.environ.get('JUMP', 60))
sym = {}
for l in open(os.environ.get('SYM', os.path.join(H, '..', '..', 'src_patch', 'build', 'patch.sym'))):
    p = l.split()
    if len(p) == 3:
        sym[p[2]] = int(p[0], 16)
script = subprocess.check_output([sys.executable, os.path.join(H, '..', 'lockstep', 'devscript.py'),
                                  str(stage), str(players)]).decode().strip()
ev = [script]
for f in range(T0, T0 + N, J):
    ev.append('%d-%d:80' % (f, f + J - 12))
    ev.append('%d-%d:180' % (f + J - 11, f + J - 1))
os.environ['SCRIPT'] = ','.join(ev)
core = os.path.expanduser('~/Library/Application Support/RetroArch/cores/genesis_plus_gx_libretro.dylib')
out = os.path.join(os.environ.get('OUT', '/tmp/gng_stall'), 'sw')
os.makedirs(os.path.dirname(out), exist_ok=True)
sys.argv = ['lr', core, rom, str(T0 + N), out]
import lrbase
lrbase.setup(globals())

frames = T0 + N
held = moved_held = moved = ups = skipped = 0
starts = []
durs = {}
SAVE = os.environ.get('SAVE')     # dir: RAM dumps taken just before the longest and some median updates
snaps = {}
import collections
why = collections.Counter()
info = {}
DMAS = os.environ.get('DMAS')
CALLS = [l.split() for l in open(rom + '.sites')] if os.environ.get('CALLS') else None
per = {}
dmas = []
dpos = [0]
cam_x = lambda r: rd(r, 0xFFA200, 2)
lin = lambda v: v - 218 if v >= 0xEB else v - 224 if v >= 224 else v + 38   # $EB-$FF: lines 241-261 (the counter jumps back $EA -> $E5)
prev_last = prev_cam = None
for f in range(1, frames + 1):
    frame_no[0] = f
    if INV and f >= T0 - 100 and f % INV_EVERY == 0:
        lrbase.w8(globals(), 0xFFC309, INV_VAL)
    L.retro_run()
    if f < T0:
        continue
    r = ram()
    if SAVE:
        snaps[rd(r, 0xFF7DFE, 2)] = r
    if rd(r, 0xFF7FF0, 4) != 0x4C495645 or rd(r, 0xFFC570, 1) or rd(r, 0xFFC571, 1):
        prev_last = prev_cam = None     # not in play, or dying: not counted
        skipped += 1
        continue
    k = (rd(r, 0xFF2BF0, 2) - 8) & 0x1F8                # the probe ring's newest entry
    e = tuple(rd(r, 0xFF2C00 + k + o, 2) for o in (0, 2, 4, 6))
    if any(e):
        durs[e[1]] = (e[3] - e[1]) * 262 + lin(e[2] >> 8) - lin(e[0] >> 8)
    if DMAS:                                            # a dma ring (see the docstring): newest entries
        n = rd(r, 0xFF2BEC, 2)
        while dpos[0] != n:
            o = 0xFF3000 + (dpos[0] & 0x7F8)
            dmas.append((rd(r, o, 1), rd(r, o + 2, 2), rd(r, o + 4, 2), rd(r, o + 6, 2)))
            dpos[0] = (dpos[0] + 8) & 0xFFFF
    if CALLS:
        pc_ = [(rd(r, 0xFF3C00 + 4 * k, 4) ^ 0x80000000) - 0x80000000 for k in range(len(CALLS))]
        if all(0 <= x < 1000 for x in pc_):         # a wrapped stamp (the V counter's second pass) drops it
            per[rd(r, 0xFF3BFE, 2)] = pc_
    info[rd(r, 0xFF7DFE, 2)] = (f, rd(r, 0xFF9408, 1), rd(r, 0xFF9410, 1), cam_x(r), rd(r, 0xFF9001, 2))
    last = rd(r, sym['fs_last'], 2)
    cam = rd(r, 0xFFA200, 2)
    started = prev_last is not None and last != prev_last
    up = started and not rd(r, sym['fs_hold'], 2)
    if started:
        ups += 1
        v = rd(r, 0xFF2BF8, 1)
        starts.append(v)
    if prev_cam is not None and cam != prev_cam and not up:
        if not started:
            why['no update started'] += 1
        else:
            ln = lin(rd(r, 0xFF2BF8, 1))
            why['started in the picture' if ln >= 38 else 'started late in VBlank (line %d+)' % (224 + ln // 4 * 4) if ln >= 17
                else 'nothing new built'] += 1
    if prev_cam is not None:
        mv = cam != prev_cam
        moved += mv
        if not up:
            held += 1
            moved_held += mv
    prev_last, prev_cam = last, cam
lin = lambda v: v - 218 if v >= 0xEB else v - 224 if v >= 224 else v + 38   # $EB-$FF: lines 241-261 (the counter jumps back $EA -> $E5)
print('(%d frames not in play)' % skipped)
print('held while moving, why:', dict(sorted(why.items())))
print('stage %d players %d, %d frames: %d updates, %d frames held (%d with the camera moving, of %d moving), camera x %d'
      % (stage, players, N, ups, held, moved_held, moved, cam))
if any(starts):
    import collections
    b = collections.Counter(min(lin(v) // 4 * 4, 60) for v in starts)
    d = sorted(x for x in durs.values() if 0 < x < 1200)
    if d:
        print('update lines: median %d, p90 %d, max %d; over 262: %d of %d'
              % (d[len(d) // 2], d[len(d) * 9 // 10], d[-1], sum(x > 262 for x in d), len(d)))
    print('update start, lines after VBlank start (4-line bins):', ' '.join('%d:%d' % kv for kv in sorted(b.items())))
if SAVE and d:
    os.makedirs(SAVE, exist_ok=True)
    ks = sorted((x, k) for k, x in durs.items() if 0 < x < 1200 and (k - 1) & 0xFFFF in snaps)
    pick = ks[-12:] + ks[len(ks) // 2 - 6:len(ks) // 2 + 6]
    for x, k in pick:
        open(os.path.join(SAVE, 'u%05d_%03d.ram' % (k, x)), 'wb').write(snaps[(k - 1) & 0xFFFF])
    print('saved', len(pick), 'dumps to', SAVE)
if os.environ.get('LIST'):
    for k in sorted(durs):
        if 0 < durs[k] < 1200 and k in info:
            print(k, durs[k], *info[k])
if DMAS:
    import collections
    act = collections.defaultdict(list)
    for v, n, dst, fr in dmas:
        if v < 0xE0:
            act[fr].append((v, n, dst))
    for k in sorted(durs):
        if durs[k] > 290 and 0 < durs[k] < 1200:
            print(k, durs[k], 'active-display DMAs:', act.get(k, []) + act.get(k + 1, []))
    tot = sum(n for v, n, dst, fr in dmas if v < 0xE0)
    print('active-display DMA bytes total', tot, 'in', len(dmas), 'DMAs')
if CALLS:
    good = [k for k in durs if k in per and 0 < durs[k] < 1200]
    long_ = [k for k in good if durs[k] > sorted(durs[g] for g in good)[len(good) * 9 // 10]]
    mid = [k for k in good if k not in long_]
    print('per call, mean lines: all %d updates / the longest tenth (%d) / difference' % (len(good), len(long_)))
    rows = []
    for i, (k, site, tgt) in enumerate(CALLS):
        a = sum(per[u][i] for u in mid) / max(1, len(mid))
        b = sum(per[u][i] for u in long_) / max(1, len(long_))
        rows.append((b - a, site, tgt, a, b))
    for dd, site, tgt, a, b in sorted(rows, reverse=True):
        if a > 0.5 or b > 0.5:
            print('  %5s -> %6s  %6.1f  %6.1f  %+6.1f' % (site, tgt, a, b, dd))
    if os.environ.get('HIST'):                      # HIST=site: that call's lines, 4-line bins
        import collections
        i = [c[1] for c in CALLS].index(os.environ['HIST'])
        h = collections.Counter(min(per[u][i] // 4 * 4, 80) for u in good)
        print('  %s lines:' % os.environ['HIST'], ' '.join('%d:%d' % kv for kv in sorted(h.items())))
    print('  durations: rest %.1f, longest tenth %.1f' % (sum(durs[k] for k in mid) / max(1, len(mid)),
                                                        sum(durs[k] for k in long_) / max(1, len(long_))))
