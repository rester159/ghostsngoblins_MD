"""Big Man (type $0A) pose log, arcade: every change of state / sub-state / step / facing / first sprite code and flip.

usage: arc_bigman_poses.py <state>     (a tools/arcade/gng.py state, e.g. arc_start.py 4 0 <state> for stage 5)
env: SLOT (stage 5: 24, 26, 27, 36, 37), DX, DY (as bigman_poses.py), FIRE=16 (the fire bit), N frames.
Codes: $1E0/$1E2/$1E4 walk, $1E6 crouch, $1F6 low crouch, $1F4 throw, $1F2 hit; attr $50 facing left, $54 right. """
import sys, os
sys.path.insert(0,'tools/arcade')
from gng import GnG
g=GnG('rom'); g.load(sys.argv[1]); m=g.mem
slot=int(os.environ.get('SLOT','27')); dx=int(os.environ.get('DX','-110')); dy=int(os.environ.get('DY','24'))
fire=int(os.environ.get('FIRE','0')); N=int(os.environ.get('N','600'))
a=0x880+48*slot
bx=m[a+6]<<8|m[a+7]; by=m[a+9]<<8|m[a+10]
m[0x506]=(bx+dx)>>8; m[0x507]=(bx+dx)&255; m[0x509]=(by+dy)>>8; m[0x50A]=(by+dy)&255
prev=None; start=0
def code():
    x=(m[a+6]<<8|m[a+7])-(m[0x9C]<<8|m[0x9D]); best=None
    for i in range(0,0x200,4):
        c,at,y,sx=m[0x1E00+i:0x1E00+i+4]
        c|=(at&0xC0)<<2; sx|=(at&1)<<8
        if 0x1e0<=c<0x200 and c not in (0x1f0,0x1f1,0x1f8,0x1f9) and abs(sx-x)<24:
            if best is None or c<best[0]: best=(c,at)
    return best
for f in range(N):
    m[0xAD]=80
    g.set_inputs(0, fire if (f//6)%2==0 else 0, 0); g.run_frame()
    c=code()
    key=(m[a+3],m[a+4],m[a+5] if m[a+4]!=1 or m[a+5]>2 else 12,m[a+0x0E],c)
    if key!=prev:
        if prev: print('  %3d frames' % (f-start))
        x=m[a+6]<<8|m[a+7]; ax=m[0x506]<<8|m[0x507]
        print('f%4d st %d/%d/%d side %d code %s attr %s | bm-arthur %+d live %d hp? %s' % (f,key[0],key[1],key[2],key[3],'%03x'%c[0] if c else '-', '%02x'%c[1] if c else '-', x-ax, m[a], ' '.join('%02x'%m[a+i] for i in range(0x10,0x20))), end='')
        prev=key; start=f
print()
print('end arthur', m[0x506]<<8|m[0x507], m[0x509]<<8|m[0x50A], 'cam', m[0x9C]<<8|m[0x9D], m[0x9E]<<8|m[0x9F], 'bm', m[a+6]<<8|m[a+7], m[a+9]<<8|m[a+10], 'on', m[a+1])
