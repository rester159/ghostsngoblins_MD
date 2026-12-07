"""Big Man (type 10) pose log, port: every change of state / sub-state / step / facing / drawn frame of one slot.

usage: bigman_poses.py <rom> <stage>     (run from the repo root)
env: SLOT (stage 5: 24, 26, 27, 36, 37; stage 2 with a restart_entry.py ROM in the building: 33), DX and DY (Arthur
put at the Big Man's x + DX, y + DY after 90 frames; DY 24 lands on its floor, DX 70 from slot 27 drops him a floor for
the throw down; NOPUT=1 leaves him), FIRE=1 (a lance every 12 frames: the hit pose), N frames, OUT + PICS (frames to
screenshot), MODE (0 1P). Sub-state 1 steps 1 and 2 (the walk toward Arthur) print as step 12.
Frames: 1-8 walk, $09-$0E / $0F-$14 the pauses, $15/$16 the throw, $17-$1C the throw down, $1D/$1E hit (right/left).
The arcade's side: tools/re/arc_bigman_poses.py. """
import sys, os
sys.path.insert(0,'tools/headless')
from fbh import Game
rom, stage = sys.argv[1], int(sys.argv[2])
slot=int(os.environ.get('SLOT','27')); dx=int(os.environ.get('DX','-110')); dy=int(os.environ.get('DY','24'))
fire=int(os.environ.get('FIRE','0')); N=int(os.environ.get('N','600')); out=os.environ.get('OUT'); pics=[int(v) for v in os.environ.get('PICS','').split(',') if v]
g=Game(rom, options={'genesis_plus_gx_overclock':'200%'}); g.launch(stage, 1)
g.w8(0xFF500D,1)
a=0xFFB800+48*slot
def w32(ad,v):
    for i,b in enumerate(v.to_bytes(4,'big')): g.w8(ad+i,b)
def w16(ad,v): g.w8(ad,(v>>8)&255); g.w8(ad+1,v&255)
if not os.environ.get('NOPUT'):
    g.run(90,0)
    bx,by=g.r16(a),g.r16(a+2)
    for i in range(3):
        w32(0xFF9000,(bx+dx)<<8); w32(0xFF9400,(by+dy)<<8); w16(0xFF9004,by+dy); g.run(1,0)
prev=None; start=0
for f in range(N):
    g.w8(0xFFC309,80)
    g.run(1, fire if (f//6)%2==0 else 0)
    step=g.r8(a+9)
    key=(g.r8(a+7),g.r8(a+8),step if g.r8(a+8)!=1 or step>2 else 12,g.r8(a+24),g.r16(a+30))
    if key!=prev:
        if prev: print('  %3d frames' % (f-start))
        print('f%4d st %d/%d/%d side %d frame %02x | bm-arthur %+d live %d on %d' % ((f,)+key+(g.r16(a)-(g.r32(0xFF9000)>>8), g.r8(a+4), g.r8(a+5))), end='')
        prev=key; start=f
    if f in pics:
        g.want_video=True; g.run(1,0); g.png('%s_%d.png'%(out,f)); g.want_video=False
print(); print('end arthur', g.r32(0xFF9000)>>8, g.r16(0xFF9004), 'bm', g.r16(a), g.r16(a+2))
