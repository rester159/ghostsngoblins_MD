"""A stage's exit played headless: the boss-dead flag ($FFC8D6 = 2) at frame KILLAT, then scripted moves; logs the
door ($FFCD40: state, column, row, dirty, art loaded, kind), the exit flag $FFCD78 and the key states $FFCB58/59.

usage: door_open.py <rom> <stage> <out prefix>     (run from the repo root)
The ROM is a restart_entry.py copy starting near the exit: stage 1 000CE440 (index 0), 2 001B20C0 (1), 3 004CE440 (2),
4 0058EC50 (3), 5 00DBEE50 (4). env: MOVE = "from:to:R|L|J|RJ|LJ,..." (the key falls where the life started: walk
back to it, then right to the door; stage 3 and 4 need jumps over a step), PICS, N, MODE (0 1P, 1 co-op, 2 Firebrand),
KILL=0 (no flag). Stage 6 (entry 015E14F0: the top floor) takes no forced flag: both Satans have to die, with the
shield ($FFA218 = 3), or the game sends Arthur back to stage 5. """
import sys, os
sys.path.insert(0,'tools/headless')
from fbh import Game, RT, LT, J
rom, stage, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
g=Game(rom, options={'genesis_plus_gx_overclock':'200%'}); g.launch(stage, int(os.environ.get("MODE","0")))
g.w8(0xFF500D,1)
def st(): return 'x %d y %d cam %d,%d | door %s | cd78 %04x cd7a %04x cb58 %02x %02x c8d6 %02x' % (g.r32(0xFF9000)>>8, g.r16(0xFF9004), g.r16(0xFF9100), g.r16(0xFF9102), ' '.join('%04x'%g.r16(0xFFCD40+2*i) for i in range(7)), g.r16(0xFFCD78), g.r16(0xFFCD7A), g.r8(0xFFCB58), g.r8(0xFFCB59), g.r8(0xFFC8D6))
print('start', st())
walk=int(os.environ.get('WALK','0')); 
for f in range(walk): g.w8(0xFFC309,80); g.run(1, RT)
print('walked', st())
kill=int(os.environ.get('KILL','1'))
killat=int(os.environ.get('KILLAT','0'))
prev=None
pics=[int(v) for v in os.environ.get('PICS','').split(',') if v]
script=os.environ.get('MOVE','')  # e.g. "100:R,200:L"
for f in range(int(os.environ.get('N','900'))):
    g.w8(0xFFC309,80)
    if kill and f==killat: g.w8(0xFFC8D6,2)
    m=0
    for part in script.split(','):
        if part:
            a,b,k=part.split(':')
            if int(a)<=f<int(b): m={'R':RT,'L':LT,'J':J,'RJ':RT|J,'LJ':LT|J}[k]
    g.run(1,m)
    key=(g.r16(0xFFCD40),g.r16(0xFFCD78),g.r16(0xFFCD7A),g.r8(0xFFCB58),g.r8(0xFFCB59))
    if key!=prev: print('f%4d'%f, st()); prev=key
    if f in pics:
        g.want_video=True; g.run(1,0); g.png('%s_%d.png'%(out,f)); g.want_video=False
print('end', st())
