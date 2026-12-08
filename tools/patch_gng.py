#!/usr/bin/env python3
"""Hardware-compatibility patcher for the Ghosts'n Goblins Genesis port.

Input : Ghosts'n Goblins (SMD) (PD).bin   (3,473,408 bytes, header checksum EE66)
Output: patched ROM, padded to a standard 4 MiB linear image.

Fixes (all verified against the disassembly of the input image):
  1. 16x `clr.w/clr.l $C00000` -> jsr to write-only stubs. A 68000 `clr` reads
     the destination before writing; reading the VDP data port while it is in
     a write mode is undefined on real hardware (lock-up / corruption) and is
     rejected by accuracy-focused emulators. Fusion/Gens ignore it.
  2. Boot: read the VDP control port before the first register write so a
     soft reset that interrupted a two-word command does not corrupt VDP init.
  3. Sound init: after releasing Z80 reset with BUSREQ held, wait for BUSACK
     again before touching Z80 RAM (the original wrote immediately).
  4. Attract mode: invalidate the logo/ranking overlay tile cache on the two
     `jmp $2CC` restart paths (taken when the demo player dies), which re-run
     VRAM init. Previously the logo was drawn with overwritten tiles until the
     ranking overlay took over.
  5. Blink + death: while Arthur blinks (post-hit invincibility, $FFC309), the
     blink routine at $5E4A copied the queued animation straight into the shown
     one. A death that starts during the blink (time-out, pit) queues the death
     sequence's terminator ($0B, no frame); the frame lookup then failed its
     range check and the game halted in the $B56 trap. The copy now skips
     animations without a frame.
  6. Header: blank (0x20) SRAM/modem/memo fields instead of 0xFF, real title,
     ROM end = 0x3FFFFF, correct checksum.

Optional: --features adds src_patch/ (menus, modes, SRAM); --maximo swaps Arthur's
sprite frames for Maximo's (art/maximo/).
"""
import os
import struct
import sys

SRC_SIZE = 0x350000
SRC_SUM = 0xEE66
OUT_SIZE = 0x400000
PATCH_BASE = 0x3F0000          # beyond the original image; padding region

CLR_W = [0x000DEA, 0x000E00, 0x113C26, 0x113C2C, 0x113D4C, 0x11D254, 0x11D25A]
CLR_L = [0x113C3C, 0x113C4C, 0x113C52, 0x119F7E, 0x119F84,
         0x11D1FC, 0x11D202, 0x11D212, 0x11D222]


def be16(v):
    return struct.pack('>H', v)


def be32(v):
    return struct.pack('>I', v)


def jsr(addr):
    return b'\x4e\xb9' + be32(addr)


def expect(rom, off, data, what):
    if bytes(rom[off:off + len(data)]) != data:
        sys.exit(f'unexpected bytes at {off:06X} ({what}); wrong input ROM?')


def put(rom, off, data):
    rom[off:off + len(data)] = data


FEATURE_BASE = 0x380000        # src_patch/link.ld


def load_symbols(path):
    syms = {}
    for line in open(path):
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


MUSIC_ATT = 8          # music volume: total-level steps of 0.75 dB (8 = -6 dB)
# Extra steps for the tunes and jingles that played far above the stage music
# (sound id: steps). Measured unclipped with tools/re/music_levels.py, as a
# console mixes its channels: the stage tunes ($2B, $33, $29) play at -22 to
# -19 dBFS, the map theme ($30) at -12.6, three times their amplitude. These
# bring each to about -20.5; the stage tunes are unchanged.
MUSIC_LEVEL = {0x1C: 13, 0x26: 7, 0x27: 9, 0x28: 9, 0x2A: 7, 0x2C: 4, 0x2D: 4,
               0x2E: 5, 0x2F: 12, 0x30: 11, 0x32: 5, 0x34: 3, 0x37: 7, 0x38: 3,
               0x3A: 4, 0x3B: 11}
SOUND_TABLE = 0x14CBF8  # 12 bytes per sound id: type, slot, stream offset


def attenuate_music(rom, att, level=None):
    """Make the music quieter in the data itself. The music (stage tunes, map
    and intro themes, jingles) is the sequencer's register streams: per track,
    per tick a word count and that many (part, register, value) writes; the
    action sound effects are separate PCM clips. Each carrier operator's total
    level ($40-$4F; the operators that set the output for the channel's
    algorithm, $B0-$B2) gets `att` more attenuation. A stream sets its
    levels and algorithms together at its start, so a tick's algorithm writes
    count for that tick's level writes; with no algorithm yet, only S4 (a
    carrier in every algorithm) is changed. No code changes and no run-time
    cost: the driver's restore of cached registers sends the same values.
    `level` adds steps per sound id (table entry 0 is id -1: the driver reads
    entry id + 1)."""
    rd16 = lambda a: int.from_bytes(rom[a:a + 2], 'big')
    rd32 = lambda a: int.from_bytes(rom[a:a + 4], 'big')
    carriers = (8, 8, 8, 8, 0xC, 0xE, 0xE, 0xF)      # bit = $40 S1, $44 S3, $48 S2, $4C S4
    done = set()
    for sid in range(64):
        e = SOUND_TABLE + 12 * sid
        if rd16(e) not in (1, 2):
            continue
        base = SOUND_TABLE + rd32(e + 4)
        steps = att + (level or {}).get(sid - 1, 0)
        for t in range(rd16(base)):
            tr = base + 4 + 20 * t
            p = base + rd32(tr + 12)
            alg = [None] * 6
            for _ in range(rd32(tr + 4)):
                n = rd16(p); p += 2
                block = [(p + 3 * k, rom[p + 3 * k], rom[p + 3 * k + 1]) for k in range(n)]
                p += 3 * n
                for a, part, reg in block:
                    if 0xB0 <= reg <= 0xB2:
                        alg[part * 3 + reg - 0xB0] = rom[a + 2] & 7
                for a, part, reg in block:
                    if 0x40 <= reg <= 0x4F and reg & 3 != 3 and a not in done:
                        ch = part * 3 + (reg & 3)
                        mask = carriers[alg[ch]] if alg[ch] is not None else 8
                        if mask >> ((reg >> 2) & 3) & 1:
                            v = rom[a + 2]
                            rom[a + 2] = (v & 0x80) | min(0x7F, (v & 0x7F) + steps)
                        done.add(a)
    return len(done)


def install_features(rom, build_dir):
    """Menus, modes and QoL code from src_patch/ (built with `make`)."""
    blob = open(build_dir + '/patch.bin', 'rb').read()
    sym = load_symbols(build_dir + '/patch.sym')
    assert FEATURE_BASE + len(blob) <= 0x3A0000, 'feature blob runs into the art banks'
    put(rom, FEATURE_BASE, blob)
    # intro.c's logos, chant and jingle, linked at $350000 (src_patch/link.ld)
    intro = os.path.join(build_dir, 'intro.bin')
    if os.path.exists(intro):
        data = open(intro, 'rb').read()
        assert 0x350000 + len(data) <= FEATURE_BASE, 'intro data runs into the code blob'
        put(rom, 0x350000, data)
    jmp = lambda a: b'\x4e\xf9' + be32(a)

    # RAM clear that keeps the persistent block (also does the VDP latch read)
    expect(rom, 0x28E, b'\x4e\xb9', 'boot jsr (fix stub)')
    put(rom, 0x28E, jsr(sym['hook_ramclear']))
    # boot menu before the title/attract: the title routine's prologue
    # (movem + jsr $BF58, 10 bytes; only caller is $2C8) jumps to hook_title,
    # which repeats that prologue
    expect(rom, 0xB7A, b'\x48\xe7\xff\xe0' + jsr(0xBF58), 'title prologue')
    put(rom, 0xB7A, jmp(sym['hook_title']) + b'\x4e\x71\x4e\x71')
    # pad routine (keeps outputs, adds per-mode mapping and pause)
    expect(rom, 0xBF72, b'\x13\xfc\x00\x40' + be32(0xA10003), 'pad routine')
    put(rom, 0xBF72, jmp(sym['hook_pad']) + b'\x4e\x71')
    # soft restarts: tell them apart from a real reset
    for a in (0x113A28, 0x11CFF0):
        expect(rom, a, jmp(0x200), 'jmp $200')
        put(rom, a, jmp(sym['warm_restart']))
    # continue countdown expired: high-score entry, then the soft restart
    expect(rom, 0x639C, b'\x2e\x7c' + be32(0xFFFFFC) + b'\x4e\xfa', 'movea + jmp $200')
    put(rom, 0x639C, jmp(sym['hook_game_over']))
    # DIP switches / Home options, bonus life, continues, demo sounds
    clr_l = lambda a: b'\x42\xb9' + be32(a)
    for site, orig, name in (
            (0x61A2, clr_l(0xFFC570), 'hook_player_init'),
            (0x7890, clr_l(0xFFC040), 'hook_score_init'),
            (0x779A, b'\x22\x14\xb2\xac\x00\x04', 'hook_score_added'),
            (0x62FA, b'\x4a\x79' + be32(0xFFC594), 'hook_continue_tick')):
        expect(rom, site, orig, name)
        put(rom, site, jsr(sym[name]))
    # the stage and life starts' lance: kept after a death as the arcade (settings.c weapon_start)
    for a in (0x9204, 0x9982, 0x104F16):
        expect(rom, a, bytes.fromhex('13fc000100ffa218'), 'stage start weapon')
        put(rom, a, jsr(sym['hook_weapon_start']) + b'\x4e\x71')
    # the throw: Home's ATTACK 4-WAY aims Arthur's new lance up or down (aim.c)
    expect(rom, 0xBA4A, jmp(0x115DFC), 'throw')
    put(rom, 0xBA4A, jmp(sym['hook_throw']))
    expect(rom, 0x6348, b'\x13\xfc\x00\x03' + be32(0xFFC500), 'continue lives')
    put(rom, 0x6348, jsr(sym['hook_continue_lives']) + b'\x4e\x71')
    expect(rom, 0x89E4, jmp(0x11C73E), 'sound play entry')
    put(rom, 0x89E4, jmp(sym['hook_sound_play']))
    # player 2: Maximo's frames (same layout as Arthur's banks) and the
    # sprite-table DMA in each stage loop
    art = os.path.join(os.path.dirname(build_dir.rstrip('/')), '..', 'art', 'maximo')
    for name, at in (('maximo_bankB.bin', 0x3C0000), ('maximo_bankA.bin', 0x3CA000)):
        data = open(os.path.join(art, name), 'rb').read()
        assert (at & 0x1FFFF) + len(data) <= 0x20000      # DMA source boundary
        put(rom, at, data)
    # Firebrand: his frames (with wing columns), flags and fireball, in the
    # 128 KiB DMA block at $3A0000
    fb = os.path.join(os.path.dirname(build_dir.rstrip('/')), '..', 'art', 'firebrand')
    for name, at, size in (('firebrand_bank.bin', 0x3A0000, 112 * 0x300),
                           ('firebrand_flags.bin', 0x3B6000, 112),
                           ('firebrand_fire.bin', 0x3B6100, 0x100),
                           ('firebrand_mapicon.bin', 0x3B6200, 0x80),
                           ('firebrand_fire_anim.bin', 0x3B6300, 0x700),
                           ('firebrand_frog.bin', 0x3B6A00, 0x1000),
                           ('firebrand_wing.bin', 0x3B7A00, 0x100)):
        data = open(os.path.join(fb, name), 'rb').read()
        assert len(data) == size, name
        assert (at & 0x1FFFF) + len(data) <= 0x20000      # DMA source boundary
        put(rom, at, data)
    # Arthur's frame upload ($68F4): Firebrand uploads his own at the sprite DMA
    expect(rom, 0x690E, jsr(0x704BE), 'Arthur frame DMA')
    put(rom, 0x690E, jsr(sym['hook_arthur_dma']))
    # stage-map marker: Firebrand's head instead of Arthur's helmet
    expect(rom, 0x113DA2, bytes.fromhex('33fc02a900c00000'), 'map marker tile')
    put(rom, 0x113DA2, jsr(sym['hook_map_marker']) + b'\x4e\x71')
    # --- engine speed (all modes) ---
    # object/player pass ($69A2): the 14-compare type chain as a table
    # (src_patch/inplace/obj_type.s; tools/re/test_inplace.py checks it)
    expect(rom, 0x69DA, bytes.fromhex('78000c2c000b000a677e'), 'object type chain start')
    expect(rom, 0x6A5E, bytes.fromhex('66000236'), 'object type chain end')
    code = open(os.path.join(build_dir, '..', 'inplace', 'obj_type.bin'), 'rb').read()
    assert len(code) <= 0x6A62 - 0x69DA
    put(rom, 0x69DA, code + b'\x4e\x71' * ((0x6A62 - 0x69DA - len(code)) // 2))
    # 40-slot object pass ($114704): the 19-compare type chain as a table
    # (src_patch/inplace/obj_sum.s; tools/re/test_ab.py checks it)
    expect(rom, 0x114746, bytes.fromhex('0c2c0007000a6700016c'), 'slot type chain start')
    expect(rom, 0x1147EE, bytes.fromhex('0c2c000c000a660000a0'), 'slot type chain end')
    code = open(os.path.join(build_dir, '..', 'inplace', 'obj_sum.bin'), 'rb').read()
    assert len(code) <= 0x1147F8 - 0x114746
    put(rom, 0x114746, code + b'\x4e\x71' * ((0x1147F8 - 0x114746 - len(code)) // 2))
    # stage 1-2 sprite build ($B258): the 12-compare type chain as a table
    # (src_patch/inplace/spr12.s; tools/re/test_ab.py checks it)
    expect(rom, 0xB2B4, bytes.fromhex('0c2c0007000a6700010c'), 'sprite build type chain start')
    expect(rom, 0xB320, bytes.fromhex('0c2c000a000a6600007c4ebafbf2603a'), 'sprite build type chain end')
    code = open(os.path.join(build_dir, '..', 'inplace', 'spr12.bin'), 'rb').read()
    assert len(code) <= 0xB330 - 0xB2B4
    put(rom, 0xB2B4, code + b'\x4e\x71' * ((0xB330 - 0xB2B4 - len(code)) // 2))
    # tombstone check ($10442A): the arcade's rules (glue.s tomb_check)
    expect(rom, 0x10442A, bytes.fromhex('4a3900ffc512670c'), 'tombstone check')
    put(rom, 0x10442A, jmp(sym['tomb_check']))
    # standing up after a crouch: no walk on the stand-up frame, as the
    # arcade's $9A6C (arthur.s stand_up, walk_gate)
    expect(rom, 0x7F98, bytes.fromhex('197c0007000c422c000b4e75'), 'crouch stand-up')
    put(rom, 0x7F98, jmp(sym['stand_up']) + b'\x4e\x71' * 3)
    expect(rom, 0x8114, bytes.fromhex('4a3900ff94596618'), 'walk gate')
    put(rom, 0x8114, jmp(sym['walk_gate']))
    # ... and the crouch-entry frame still walks, as the arcade's ($9305, $940E)
    expect(rom, 0x7E56, bytes.fromhex('197c0001000b'), 'crouch entry')
    put(rom, 0x7E56, jsr(sym['crouch_in']))
    # ladder bottom: off the ladder above the floor he falls the next frame,
    # as the arcade's, instead of snapping down (arthur.s lad_exit, ground_snap)
    expect(rom, 0x7E42, bytes.fromhex('422c00080c2c00040009'), 'ladder end')
    put(rom, 0x7E42, jsr(sym['lad_exit']) + b'\x4e\x71' * 2)
    expect(rom, 0x8698, bytes.fromhex('610000aa4a80'), 'ground floor snap')
    put(rom, 0x8698, jsr(sym['ground_snap']))
    # armor lost on the hit frame (arcade $0158), not at the knockback's
    # landing; the knockback keeps its own marker (arthur.s kb_*)
    expect(rom, 0x5FA4, bytes.fromhex('197c00780009'), 'armored hit')
    put(rom, 0x5FA4, jsr(sym['kb_hit']))
    expect(rom, 0x5AAE, bytes.fromhex('4a2c00286614'), 'hit dispatch')
    put(rom, 0x5AAE, jmp(sym['kb_dispatch']))
    expect(rom, 0x5ADC, bytes.fromhex('4a2c002866000370'), 'knockback armor check')
    put(rom, 0x5ADC, bytes.fromhex('4a2c004367000370'))     # tst.b 67(a4); beq: the marker
    expect(rom, 0x5B44, bytes.fromhex('4a2c002867025c40'), 'knockback animation')
    put(rom, 0x5B44, jsr(sym['kb_anim']) + b'\x4e\x71')
    expect(rom, 0x5CD4, bytes.fromhex('197c00010028'), 'knockback landing armor')
    put(rom, 0x5CD4, jsr(sym['kb_land']))
    # ... and its handler pick ($6A88, an 11-compare chain on d4) by table
    expect(rom, 0x6A88, bytes.fromhex('0c44000d67000516'), 'object handler chain')
    put(rom, 0x6A88, jmp(sym['obj_dispatch']))
    # stage 1's 40-slot pass ($768A): its 9-compare type chain by table
    expect(rom, 0x76A4, bytes.fromhex('0c2c0007000a670000b0'), 'stage-1 slot type chain')
    put(rom, 0x76A4, jmp(sym['slot_dispatch']))
    # sprite buffer clear before each sprite build (128 single clr.l): movem.
    # At the entry of each stage's build it is also the render-skip gate
    # (glue.s hook_sat_dma / render_gate); $1118BC is the stage-6 "no
    # sprites" path, not a build.
    for a in (0x9A0E, 0x105502, 0x106434, 0x10F3D2, 0x110368, 0x11130C, 0x1118BC, 0x111B1A):
        expect(rom, a, bytes.fromhex('43f900ffb500707f429951c8fffc'), 'sprite buffer clear')
        put(rom, a, jsr(sym['clear_sat' if a == 0x1118BC else 'render_gate']) + b'\x4e\x71' * 4)
    # render skip: decided at the start of every stage-loop update (pace.c)
    expect(rom, 0x6938, jmp(0x114F58), 'update start')
    put(rom, 0x6938, jmp(sym['pace_hook']))
    # attract overlay unchanged: only the rows the HUD writes over go again
    expect(rom, 0x11CED6, bytes.fromhex('7800600000b0'), 'attract overlay unchanged')
    put(rom, 0x11CED6, jmp(sym['ovl_keep']))
    # frame skip: an update that ran past the VBlank is followed at once, not
    # a frame later (glue.s vbl_wait; pace.c holds that one's uploads); the
    # loops' own VBlank test after the wait goes, as it only repeated it
    expect(rom, 0x113E5E, bytes.fromhex('303900c00004'), 'VBlank wait')
    put(rom, 0x113E5E, jmp(sym['vbl_wait']))
    for a in (0x10EC66, 0x10FB3C, 0x110B0C, 0x11158A, 0x11772A, 0x1187A2, 0x118D0C, 0x119812, 0x5BC, 0x104812):
        at = a + (6 if a in (0x5BC, 0x104812) else 4) + 10
        long_beq = rom[at:at + 2] == b'\x67\x00'
        expect(rom, at - 10, bytes.fromhex('303900c0000408000003'), 'loop VBlank test')
        put(rom, at, b'\x4e\x71' * (2 if long_beq else 1))
    expect(rom, 0x92A0, bytes.fromhex('4ebac05633fc002f00ffb204'), 'stage-1 sprite build')
    put(rom, 0x92A0, jmp(sym['render_gate1']))
    expect(rom, 0x4CBE, bytes.fromhex('7000303900ffb20c'), 'stage-1 second sprite pass')
    put(rom, 0x4CBE, jmp(sym['render_gate2']) + b'\x4e\x71')
    # sound driver request scan: byte-wise instead of 512 single-bit tests, and
    # the restored frequencies as $A4+c/$A0+c pairs (one YM2612 latch for
    # $A4-$A6; the original's ascending order put held notes off after every
    # sound effect). The music data needs no change: its notes are the arcade's.
    expect(rom, 0x11CADC, bytes.fromhex('700072003600'), 'sound request scan')
    put(rom, 0x11CADC, jmp(sym['sound_scan']))
    attenuate_music(rom, MUSIC_ATT, MUSIC_LEVEL)
    # boss hit points as the arcade's: Astaroth 10 ($DB1B; port 6), the Satans 10
    # ($BEF1; port 4); the dragon's head 6 ($D596; port 10) is set by dragon.c
    for a, old, new in ((0x111C00, '197c0006000b', '197c000a000b'), (0x110586, '197c0004000b', '197c000a000b')):
        expect(rom, a, bytes.fromhex(old), 'boss hit points')
        put(rom, a, bytes.fromhex(new))
    # Unicorn (stage 1 boss, handler $706FA): its walk ($70A44) doesn't follow the floor.
    # The arcade's walk only moves it ($A435-$A449, no floor check); the port
    # snapped it to the floor within 8 px ($70AE2), so walking off the raised
    # ground (y 78.6) dropped it to 70.6 just before a jump, and the jump ran
    # 8 px low.
    expect(rom, 0x70A70, bytes.fromhex('610000706016'), 'unicorn walk floor snap')
    put(rom, 0x70A70, b'\x4e\x71\x4e\x71')
    # stage 1's terrain map window as the arcade's (cam/16 - 15 .. + 16, not
    # - 8 .. + 23), so the columns past the screen hold what the arcade's do
    # (arthur.s map_start_*): the unicorn's landing probe at the arena's end
    for a, reg in ((0x93E0, 'd6'), (0x9454, 'd0')):
        n = {'d6': 6, 'd0': 0}[reg]
        expect(rom, a, bytes([0xE8, 0x48 | n, 0x51, 0x40 | n, 0x6A, 0x02, 0x70 | (n << 1), 0x00]), 'stage-1 map window')
        put(rom, a, jsr(sym['map_start_' + reg]) + b'\x4e\x71')
    # the Satans (stages 5 and 6): the arcade's handler (satan.c) for the port's
    # states 0 and 1; its death (state 2) and removal/key (state 3) stay
    for a, old in ((0x110578, '4a2c0005670002c8'), (0x1105C6, '4a2c0005670002' + '7a')):
        expect(rom, a, bytes.fromhex(old), 'Satan state entry')
        put(rom, a, jsr(sym['hook_satan']) + b'\x60\x00' + be16(0x110846 - (a + 8)))
    # ... and the arcade's 22-frame burst before its death's score phase
    expect(rom, 0x11080E, bytes.fromhex('4a2c00086620'), 'Satan death entry')
    put(rom, 0x11080E, jsr(sym['hook_satan_die']))
    expect(rom, 0x11082C, jsr(0xB7F2), 'Satan death sound')
    put(rom, 0x11082C, b'\x4e\x71' * 3)
    # its score phase a frame shorter: the burst takes one more count (glue.s)
    expect(rom, 0x110826, bytes.fromhex('397c003f0024'), 'Satan score phase')
    put(rom, 0x110826, bytes.fromhex('397c003e0024'))
    # the arcade's second random ($68F9, $6E/$6F = $FFC62C, arcrand.c) is seeded
    # at power-on and game start only: the ten stage inits reloaded $87CD
    for a in (0x9C0, 0x104728, 0x10EB60, 0x10FA2A, 0x1109D0, 0x111450, 0x11761C,
              0x118688, 0x118BEC, 0x1196C8):
        expect(rom, a, bytes.fromhex('42b900ffc62c'), 'random state clear')
        put(rom, a, bytes.fromhex('423900ffc62f'))         # clr.b $FFC62F (unused) instead
        expect(rom, a + 14, bytes.fromhex('33fc87cd00ffc62c'), 'random seed')
        put(rom, a + 14, b'\x4e\x71' * 4)
        if a == 0x9C0:
            expect(rom, a + 22, bytes.fromhex('13fc000000ffc62e'), 'random last')
            put(rom, a + 22, b'\x4e\x71' * 4)
        else:
            expect(rom, a + 22, bytes.fromhex('423900ffc62e'), 'random last')
            put(rom, a + 22, b'\x4e\x71' * 3)
    # a new game starts with 0 points, as the arcade's: the port's start block
    # ($28EEE, copied to $FFC000 by $7874) gave 600
    expect(rom, 0x28EEE, bytes.fromhex('0000060000010000'), 'start score')
    put(rom, 0x28EEE, bytes(4))
    # weapons against enemy shots on odd frames (shots.c, arcade $F3CE)
    expect(rom, 0x5930, bytes.fromhex('082c000000106600007e'), 'odd-frame shot check')
    put(rom, 0x5930, jsr(sym['shot_check']))
    # man-eater plant (arcade type 17, port index 2) hit box as the arcade's
    # ($EF62 / $F040: +-12 x, +-16 y): no weapon shift of 18 px along its
    # flight and no 5 px y offset ($6C0E), y range 32 instead of 37
    expect(rom, 0x6BB8, bytes.fromhex('6606'), 'plant box shift')
    put(rom, 0x6BB8, bytes.fromhex('6006'))
    for w in range(5):                  # $2AC94: 5 weapons x 18 kinds x 16 bytes
        r = 0x2AC94 + (w * 18 + 2) * 16
        expect(rom, r, bytes.fromhex('000c0018001000'), 'plant box')
        expect(rom, r + 7, b'\x25', 'plant box y range')
        put(rom, r + 7, b'\x20')
    # the dragon (stages 3, 4, 6) as the arcade's (dragon.c, dragon_glue.s):
    # its type-12 handler, the spawn position (stage 6: the absolute record in
    # the tower), every segment open to weapons, the arcade's weapon box, score
    # index and weapon-2 pass-through, and its fire flying straight along its side
    expect(rom, 0x106F80, bytes.fromhex('48e70ffe0c2c000c000a'), 'dragon handler')
    put(rom, 0x106F80, jmp(sym['dragon_entry']))
    expect(rom, 0x106F10, bytes.fromhex('301306400180348002800000ffffe18825400010'
                                        '322b000e064100403541000202810000ffffe18925410014'), 'dragon spawn position')
    put(rom, 0x106F10, jsr(sym['dragon_spawn_pos']) + b'\x60\x24' + b'\x4e\x71' * 18)
    # the object pass skipped the weapon test for every dragon node but the head
    expect(rom, 0x105798, bytes.fromhex('4a2c00066600009e'), 'dragon body weapon test')
    put(rom, 0x105798, b'\x4e\x71' * 4)
    # speed: the weapon test's set-up and call are skipped for every slot that
    # isn't live and on screen, all types but 8 (dragon_glue.s dragon_wtest:
    # the same RAM and registers as the test, which finds nothing for them)
    expect(rom, 0x114D58, bytes.fromhex('0c2c000c000a') + jmp(0x105796), 'weapon test entry')
    put(rom, 0x114D58, jmp(sym['dragon_wtest']) + b'\x4e\x71' * 3)
    # weapon-hit table ($2AC94: 5 weapons x 18 kinds x 16 bytes; kind 11 = type 12):
    # box x +-12, y +-10 (arcade $F0A0; port +-16, +-16), score index 4 (200,
    # $F0E4; port 9 = 1,000), and weapon 2 passes through (the arcade's $F0EB
    # is per weapon, 0 for weapon 2 against every enemy; the port stopped it here)
    for w in range(5):
        a = 0x2AC94 + (w * 18 + 11) * 16
        expect(rom, a, bytes.fromhex('0010002000100020f8010901'), 'dragon weapon box')
        put(rom, a, bytes.fromhex('000c0018000a0014f80104') + (b'\x00' if w == 2 else b'\x01'))
    # its fire (type 9): no aim at Arthur ($107510 `jsr $7442`, the direction
    # stays the side set by dragon.c), and 3.125 px/frame straight ahead
    expect(rom, 0x107510, bytes.fromhex('4eb90000744219400018'), 'dragon fire aim')
    put(rom, 0x107510, b'\x4e\x71' * 5)
    expect(rom, 0x107540, bytes.fromhex('43f90005052a'), 'dragon fire speed table')
    put(rom, 0x107540, b'\x43\xf9' + be32(sym['dragon_fire_vel']))
    # stage 4 type-14 enemy: any size-class change moves it by the arcade's
    # anchor difference (glue.s size_shift); the port trapped on 10 -> 1
    expect(rom, 0x10F816, bytes.fromhex('7000102c0019'), 'type-14 size class change')
    put(rom, 0x10F816, jmp(sym['size_shift']))
    # the arcade's stage-draw wait before play (pad.c stage_hold), at the entry
    # of each stage loop (all ten set the sr and 'LIVE' the same way)
    for a in (0x5A8, 0x1046E4, 0x10EB26, 0x10F9F0, 0x110994, 0x111414, 0x1175BA,
              0x11864C, 0x118BB0, 0x11968C):
        expect(rom, a, bytes.fromhex('46fc230023fc4c49564500ff7ff0'), 'stage loop entry')
        put(rom, a, jsr(sym['stage_hold_entry']) + b'\x4e\x71' * 4)
    # Arthur's weapons drawn 8 px low: their builder used y = 360 + camera - y,
    # every other builder 352 (all five weapons and their burst frames)
    expect(rom, 0x115994, bytes.fromhex('06410168'), 'weapon sprite y')
    put(rom, 0x115994, bytes.fromhex('06410160'))
    # Stage 1's background palette ($13FE2, loaded at $3B0): these entries were
    # the arcade's 4-bit colours rounded down to 3 bits, a step too dark (the
    # red-orange hill dirt and tree trunks, muddy greys). The nearest 3-bit
    # colour of what the arcade shows there (tools/re/s1_bg_compare.py). Line 2's
    # three are also the dirt sprites', the forest's flying knights' and the
    # HUD's "PLAYER 1" shading, whose arcade colours round the same way. Line 3
    # entry 9 stays: it is the HUD timer's second colour (215 background px).
    for i, old, new in ((16 + 3, 0x026, 0x046), (16 + 6, 0x082, 0x084), (16 + 7, 0x222, 0x444),
                        (16 + 8, 0x244, 0x444), (16 + 9, 0x26A, 0x46A), (16 + 10, 0x2A6, 0x4A6),
                        (32 + 2, 0x022, 0x024), (32 + 3, 0x026, 0x046), (32 + 10, 0x268, 0x468),
                        (48 + 2, 0x020, 0x040), (48 + 3, 0x022, 0x024)):
        expect(rom, 0x13FE2 + 2 * i, be16(old), 'stage 1 palette entry')
        put(rom, 0x13FE2 + 2 * i, be16(new))
    # Stage 1's water (tiles 253-256 at $C062, only ever drawn as water with
    # line 3): the arcade cycles its colours 42-44 ($EE00, glue.s water_cycle);
    # the port's tiles were converted at the phase where 44, the wave crests, is
    # black, so its crest pixels became black (1). They get line 3's 15 ($CA6,
    # the crest colour; the HUD timer's too, so it stays fixed: lit, as the
    # arcade's crests are 3 frames in 4).
    for t, px in ((253, ((0, 2), (1, 1), (2, 3), (4, 5), (6, 6), (7, 1))),
                  (254, ((1, 0), (1, 2), (1, 4), (4, 4), (4, 7), (5, 2), (6, 3), (6, 6))),
                  (255, ((2, 1),))):
        for x, y in px:
            a = 0xC062 + (t - 1) * 32 + y * 4 + x // 2
            sh = 0 if x & 1 else 4
            assert rom[a] >> sh & 15 == 1, 'water crest pixel at %#x' % a
            put(rom, a, bytes([rom[a] | 15 << sh]))
    # final-room flames (type 10, builder $AF4A): their left and right 16 px halves swapped, in the final room
    # only (the same records draw the Big Men of stages 2 and 5): bigman.s bm_piece_x, install_big_man_edge
    # zombies coming out of the ground or sinking: the arcade's 1- and 2-piece
    # frames 8 px higher (glue.s zombie_y)
    expect(rom, 0x7CF8, bytes.fromhex('3a873b7c0f000002'), 'zombie sprite y')
    put(rom, 0x7CF8, jsr(sym['zombie_y']) + b'\x4e\x71')
    # after the second loop's ending: play on from stage 1 (glue.s loop_again)
    expect(rom, 0x113A1C, bytes.fromhex('527900ff7fd0'), 'second-loop ending')
    put(rom, 0x113A1C, jmp(sym['loop_again']))
    # continue countdown: 640 frames shown as frames / 64 (the arcade's BCD
    # counter from 10, a step every 64 frames: $785D, $78A6), and Start with
    # fire or jump in Arcade mode (glue.s cont_start)
    expect(rom, 0x62C2, bytes.fromhex('33fc025800ffc594'), 'continue countdown length')
    put(rom, 0x62C2, bytes.fromhex('33fc028000ffc594'))
    expect(rom, 0x6312, bytes.fromhex('80fc003c'), 'continue countdown digit')
    put(rom, 0x6312, bytes.fromhex('80fc0040'))
    expect(rom, 0x6328, bytes.fromhex('0839000000ff70006600ffc6'), 'continue start test')
    put(rom, 0x6328, jsr(sym['cont_start']) + bytes.fromhex('6600ffc8') + b'\x4e\x71')
    # checkpoint: the arcade only refills the timer ($ED73); the port also
    # stopped the hurry tune and restarted the stage music with <= 15 s left
    expect(rom, 0x103CBE, b'\x62\x12', 'checkpoint music restart')
    put(rom, 0x103CBE, b'\x60\x12')
    # the random source runs on like the arcade's frame counter (glue.s rng_*),
    # and the item cycle carries over (item_init)
    for a in (0x927C, 0x99EC, 0x104F7E, 0x1054E2, 0x10F2D4, 0x11026A, 0x111226, 0x111AF2):
        expect(rom, a, bytes.fromhex('522b000649f900ffb800'), 'random counter step')
        put(rom, a, jsr(sym['rng_tick']) + b'\x4e\x71\x4e\x71')
    # moving platforms stand still a frame at each segment change (glue.s mover_load)
    expect(rom, 0x106B24, bytes.fromhex('3958001c195800181950001a'), 'platform mover load')
    put(rom, 0x106B24, jsr(sym['mover_load']) + b'\x4e\x75' + b'\x4e\x71' * 2)
    for a in (0x10F59C, 0x11A3CC, 0x11A5EA):
        expect(rom, a, bytes.fromhex('650272003941001c'), 'platform mover load')
        put(rom, a, jsr(sym['mover_load2']) + b'\x4e\x75')
    # ... and the rank creeps up with play time (glue.s rank_creep, arcade
    # $EEB9); a stage clear adds 4 to the base rank ($FFC501, arcade <$61 at
    # $6C58), not to the crept working rank $FFA208 the stage-end blocks load
    for a in (0x8A802, 0x117CEC, 0x118272, 0x11929E):
        expect(rom, a, bytes.fromhex('177900ffa208000e'), 'stage-end rank load')
        put(rom, a, bytes.fromhex('177900ffc501000e'))
    for a in (0x91D4, 0x9952, 0x104EE6):
        expect(rom, a, bytes.fromhex('41f900014f60'), 'random counter init')
        put(rom, a, jsr(sym['rng_init']))
    expect(rom, 0x25A8, bytes.fromhex('41f900ffc700'), 'item cycle save')
    put(rom, 0x25A8, jsr(sym['item_save']))
    expect(rom, 0x25DA, bytes.fromhex('41f90006ea6a'), 'item cycle init')
    put(rom, 0x25DA, jsr(sym['item_init']))
    # shot-slot art upload: the fireball instead of the lance
    expect(rom, 0x11711E, jsr(0x704BE), 'shot art DMA')
    put(rom, 0x11711E, jsr(sym['hook_shot_dma']))
    # item pickups: armor/weapon copied back from the item context
    for a in (0x116472, 0x116884):
        expect(rom, a, bytes.fromhex('13eb000900ffc32813eb001100ffa218'), 'item copy-back')
        put(rom, a, jsr(sym['hook_item_copy']) + b'\x4e\x71' * 5)
    # Firebrand's wing pickups: weapons made into wings or point items as they are
    # made (item state 0, both slots), the wing drawn in the torch's frames
    expect(rom, 0x116A7E, bytes.fromhex('422c0018422c0019'), 'item state 0')
    put(rom, 0x116A7E, jsr(sym['hook_item_new']) + b'\x4e\x71')
    expect(rom, 0x1169DE, bytes.fromhex('41f90029ca00d1c0'), 'item streamer source')
    put(rom, 0x1169DE, jsr(sym['hook_item_art']) + b'\x4e\x71')
    # Astaroth is hurt by the cross only: Firebrand's fireball hurts him too (glue.s)
    expect(rom, 0xBEAE, bytes.fromhex('102b0008c006'), 'weapon mask test')
    put(rom, 0xBEAE, jsr(sym['hook_weapon_mask']))
    # the big-art enemy lists ($114318, $11C304, $11C458: Red Arremers (type 5) into
    # the two art streams $FFC6C4/$FFC6F4, type 4 into 4 slots, type 2 into 3) fault
    # (15, $83, $88: the game stops) on one more than they hold on screen. Firebrand
    # flew stage 6's tower with three Arremers on screen; the extra one is now skipped
    # for that frame (its art not streamed) instead.
    for at, orig, nxt in ((0x114352, '640000aa', 0x1143D0), (0x11438A, '62000052', 0x1143D0),
                          (0x1143AE, '6400003e', 0x1143D0), (0x11C33E, '640000aa', 0x11C3BC),
                          (0x11C376, '62000052', 0x11C3BC), (0x11C39A, '6400003e', 0x11C3BC),
                          (0x11C49C, '640000fa', 0x11C568), (0x11C4D4, '620000a2', 0x11C568),
                          (0x11C4F8, '6400008e', 0x11C568)):
        expect(rom, at, bytes.fromhex(orig), 'big-art list overflow fault')
        put(rom, at, bytes.fromhex(orig[:4]) + (nxt - at - 2).to_bytes(2, 'big'))
    # the stage-end key's contact test: Firebrand takes it standing (firebrand.c fb_key_y)
    for a in (0x8A920, 0x117E10, 0x118396, 0x1193D8):
        expect(rom, a, bytes.fromhex('397900ff90040002'), 'stage-end key: player y')
        put(rom, a, jsr(sym['hook_key_y']) + b'\x4e\x71')
    # stage 6's cross check: Firebrand passes it (firebrand.c fb_gate_weapon)
    expect(rom, 0x119E16, bytes.fromhex('123900ffa218'), 'cross check weapon')
    put(rom, 0x119E16, jsr(sym['hook_cross_gate']))
    # Firebrand's Vendetta (vendetta.c): the stages' far ends as the restart
    # entries for checkpoint 0, and the checkpoint passed walking left
    expect(rom, 0x103E72, bytes.fromhex('43fa0258d2c0'), 'restart entry lookup')
    put(rom, 0x103E72, jsr(sym['vd_start_entry']))
    expect(rom, 0x103CB0, bytes.fromhex('b27000006300 0044'.replace(' ', '')), 'checkpoint mark test')
    put(rom, 0x103CB0, jsr(sym['vd_cp_cmp']) + b'\x63\x42')
    # ... and its camera ahead of him, put on him at each start
    expect(rom, 0x10415C, bytes.fromhex('90414a406b36'), 'camera x gap')
    put(rom, 0x10415C, jsr(sym['vd_cam_xgap']))
    expect(rom, 0x1042BE, bytes.fromhex('302c0002906b000a04408000d06b000a4e75'), 'camera new x')
    put(rom, 0x1042BE, jmp(sym['vd_cam_lead']))
    expect(rom, 0x1041E6, bytes.fromhex('90414a2b0001'), 'camera y gap')
    put(rom, 0x1041E6, jsr(sym['vd_cam_ygap']))
    expect(rom, 0x1042D0, bytes.fromhex('7000102b0005'), 'camera speed lookup')
    put(rom, 0x1042D0, jmp(sym['vd_cam_speed']))
    expect(rom, 0x104372, bytes.fromhex('3740002037410022 6148'.replace(' ', '')), 'camera set-up end')
    put(rom, 0x104372, jsr(sym['vd_cam_init']) + b'\x4e\x71' * 2)
    for a in (0x110A2C, 0x119724):
        expect(rom, a, bytes.fromhex('33fc1d0000ff910033fc060000ff910223fc001d000000fff42823fc0006000000fff42c'),
               'stage 6 camera start')
        put(rom, a, jsr(sym['vd_cam_s6']) + b'\x60\x1c' + b'\x4e\x71' * 14)
    # ... and its opening: the Satan of stage 6's top room leaves no key
    # (vendetta_glue.s vd_satan_gone, over the removal's `jsr $10EA0C` /
    # `clr.w 4(a4)`)
    expect(rom, 0x110558, bytes.fromhex('4ebae4b2426c0004'), 'Satan removal')
    put(rom, 0x110558, jsr(sym['vd_satan_gone']) + b'\x4e\x71')
    # co-op death handling (Arthur respawns instead of restarting the stage)
    expect(rom, 0x61DC, b'\x4a\x79' + be32(0xFFC570), 'death handling tst')
    put(rom, 0x61DC, jsr(sym['hook_p1_death']))
    # ($644, stage 1's: the water colour cycle first, glue.s water_cycle)
    for a in (0x644, 0x104888, 0x10ECD0, 0x10FBA6, 0x110B7E,
              0x1115FA, 0x1177A6, 0x118816, 0x118D80, 0x119896):
        expect(rom, a, jsr(0x704BE), 'sprite table DMA')
        put(rom, a, jsr(sym['water_cycle' if a == 0x644 else 'hook_sat_dma']))
        # a held frame writes these $4E bytes' scroll itself and returns past them
        expect(rom, a + 6, bytes.fromhex('33fc000000a11100323cffff23fc7c00000300c0000433fc000000c00000'
                                         '303900ff9100444033c000c0000023fc4000001000c0000433fc000000c00000'
                                         '303c0010907900ff910233c000c00000'), 'scroll after the sprite table DMA')
    # English / Japanese logo: title palette source and attract overlay sources
    lea = lambda reg, a: bytes([0x41 | (reg << 1), 0xF9]) + be32(a)
    expect(rom, 0xBB8, lea(0, 0x2045E8), 'title palette lea')
    put(rom, 0xBB8, jsr(sym['hook_title_pal']))
    for a, reg, src, name in ((0x11CE80, 0, 0x320000, 'ovl_tiles1'),
                              (0x11CE86, 1, 0x320920, 'ovl_map'),
                              (0x11CF0C, 0, 0x320260, 'ovl_tiles2'),
                              (0x11CF2C, 0, 0x3206E0, 'ovl_tiles3')):
        expect(rom, a, lea(reg, src), 'overlay lea')
        put(rom, a, jsr(sym[name]))
    expect(rom, 0x11CE96, bytes.fromhex('3c3c000074087604'), 'overlay logo rows')
    put(rom, 0x11CE96, jsr(sym['ovl_rows1']) + b'\x4e\x71')
    install_stage_end(rom, sym)
    install_crow_tdevil(rom, sym)
    install_door2(rom, sym)
    install_hud(rom, sym)
    install_petite(rom, sym)
    install_slot_fraction(rom, sym)
    install_big_man(rom)
    install_astaroth(rom, sym)
    install_ending(rom, sym)
    install_bossart(rom, sym)
    install_rowfast(rom, sym)
    install_terrain(rom, sym)
    install_boxes(rom, sym)
    install_burst(rom)
    install_big_man_edge(rom, sym)
    install_win_chan(rom, sym)
    install_speed(rom, sym)
    install_parallax(rom, sym)
    install_vd_map(rom, sym)
    install_segswap(rom, sym)
    install_vd_mirror(rom, sym)


def install_segswap(rom, sym):
    """Stage 2's segment, window and bank changes without the display off (src_patch/segswap.c,
    tools/seg_reindex.py)."""
    import seg_reindex
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    expect(rom, 0x11A8B6, bytes.fromhex('61000150b07900ffb00c66000074300661 0000fcb07900ffb01c66000064'.replace(' ', '')),
           'stage 2 window and segment tests')
    put(rom, 0x11A8B6, jsr(sym['seg_check']) + bytes.fromhex('66000078') + bytes.fromhex('6012') + b'\x4e\x71' * 9)
    expect(rom, 0x11AA4E, jsr(sym['par_dispoff']) + bytes.fromhex('4e7161d0'), 'stage 2 bank change (display off)')
    put(rom, 0x11AA4E, jmp(sym['bank_hook']))
    seg_reindex.install(rom, sym, put, be32)


def install_parallax(rom, sym):
    # stage 1's far mountains scroll slower (src_patch/parallax.s): every stage loop's
    # $FF9600 copy, after its scroll write, goes through par_9600 first
    for a in (0x698, 0x1048DC, 0x10ED24, 0x10FBFA, 0x110BD2, 0x11164E, 0x1177FA, 0x11886A, 0x118DD4, 0x1198EA):
        expect(rom, a, jsr(sym['copy9600']) + bytes.fromhex('600c'), 'stage loop $FF9600 copy (speed)')
        put(rom, a, jsr(sym['par_9600']))
    # every display off (a new screen) puts the whole-screen scroll back
    for a in (0xCBE, 0xD52, 0xE1E, 0x95A4, 0x104BB8, 0x10F00C, 0x10FEBC, 0x110EC0, 0x111932, 0x113BA6, 0x11545E,
              0x11A7EA, 0x11AA4E, 0x11D186):
        expect(rom, a, bytes.fromhex('33fc810400c00004'), 'display off')
        put(rom, a, jsr(sym['par_dispoff']) + b'\x4e\x71')
    # stage 3's back wall (two 16x16 rock blocks) at half speed: each block's pixels
    # pre-rolled right by 0-15 px, for par_9600's tile upload (parallax.s w3_wall)
    TILES = 0x218B30                    # stage 3's background tile art, tile 0 (raw 4bpp)
    expect(rom, TILES + 0x44 * 32, bytes.fromhex('1222222211211222'), 'stage 3 wall tile $44')
    order = (0x44, 0x4B, 0x50, 0x72, 0x74, 0x7A, 0x81, 0x83)
    blocks = ((0x81, 0x50), (0x4B, 0x44), (0x83, 0x7A), (0x72, 0x74))   # (left, right) tile pairs
    tile = lambda t: rom[TILES + t * 32:TILES + t * 32 + 32]
    table = bytearray()
    for s in range(16):
        rolled = {}
        for left, right in blocks:
            L, R = bytearray(32), bytearray(32)
            for y in range(8):
                row = tile(left)[y * 4:y * 4 + 4] + tile(right)[y * 4:y * 4 + 4]
                n = [(row[i // 2] >> (4 if i % 2 == 0 else 0)) & 15 for i in range(16)]
                n = [n[(i - s) % 16] for i in range(16)]
                b = bytes(n[i] << 4 | n[i + 1] for i in range(0, 16, 2))
                L[y * 4:y * 4 + 4], R[y * 4:y * 4 + 4] = b[:4], b[4:]
            rolled[left], rolled[right] = L, R
        for t in order:
            table += rolled[t]
    put(rom, sym['wall3'], bytes(table))


def install_vd_map(rom, sym):
    # Firebrand's Vendetta's stage map, mirrored and renumbered (tools/vendetta/vd_map.py,
    # vendetta_glue.s vd_map_*): the plane B table, its box tiles, the marker table
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vendetta'))
    import vd_map
    table, patches, mark, far = vd_map.build(rom)
    assert len(patches) <= 16
    put(rom, sym['vdm_nt'], table)
    put(rom, sym['vdm_mark'], mark)
    put(rom, sym['vdm_far'], far)
    put(rom, sym['vdm_tiles'], len(patches).to_bytes(2, 'big') + b''.join(t.to_bytes(2, 'big') + d for t, d in patches))
    expect(rom, 0x113BDA, bytes.fromhex('41f900265d54'), 'stage map plane B table')
    put(rom, 0x113BDA, jsr(sym['vd_map_b']))
    expect(rom, 0x113CB2, bytes.fromhex('41f900267e2a'), 'stage map marker table')
    put(rom, 0x113CB2, jsr(sym['vd_map_tab']))
    for a in (0x113D32, 0x113D74):
        expect(rom, a, bytes.fromhex('0c39000400ffc512'), 'stage map far-stage test')
        put(rom, a, jsr(sym['vd_map_far']) + b'\x4e\x71')


def install_vd_mirror(rom, sym):
    # Firebrand's Vendetta shown mirrored, left to right (src_patch/vdmirror.s): plane B's
    # column streamer and each stage's row upload draw the mirrored table (the scroll,
    # parallax.s's exits; the sprites, glue.s hook_sat_dma; the pad, pad.c)
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    expect(rom, 0x94D8, bytes.fromhex('0c79ffff00ffb002'), 'column streamer entry')
    put(rom, 0x94D8, jmp(sym['vdm_col']) + b'\x4e\x71')
    for a in (0x970C, 0x104CF8, 0x10FFFE, 0x110FD2, 0x1155BE, 0x11A968):
        expect(rom, a, bytes.fromhex('41f900ff0a00303c0100') + jsr(0x704BE), 'row upload')
        put(rom, a + 10, jsr(sym['vdm_row_dma']))


def install_speed(rom, sym):
    """Co-op speed (speed.s; Fixed 82): slot loops in fewer cycles, the same RAM and VDP writes."""
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    # the sound driver's YM writes: buffered during its tick, one bus request at the end
    # ... and the sequencer's writes in one loop, the cache's common case inline
    # stages 2-6: the two passes over the $FFE000 objects, the off-screen wait inline
    expect(rom, 0x9B52, bytes.fromhex('48e70f9e0c79000200ffcd78'), 'object pass 1')
    put(rom, 0x9B52, jmp(sym['obj_pass1']))
    expect(rom, 0x9D66, bytes.fromhex('48e7fff847f900ffb140'), 'object pass 2')
    put(rom, 0x9D66, jmp(sym['obj_pass2']))
    expect(rom, 0x106D10, bytes.fromhex('48e70f9e0c79000200ffcd78'), 'object pass, stage 3')
    put(rom, 0x106D10, jmp(sym['obj_pass3']))
    expect(rom, 0x111248, bytes.fromhex('47f900ffce0036b900ff9100'), 'object pass, stage 6')
    put(rom, 0x111248, jmp(sym['obj_pass6']))
    expect(rom, 0x11CA40, bytes.fromhex('48e7e08041f900ff86507032'), 'channel 6 restore requests')
    put(rom, 0x11CA40, jmp(sym['ch6_req']))
    expect(rom, 0x11C8FC, bytes.fromhex('70001019720012197400141948e71c80'), 'sequencer write loop')
    put(rom, 0x11C8FC, jmp(sym['seq_writes']))
    expect(rom, 0x11C6E6, bytes.fromhex('40e746fc2700'), 'sound tick entry')
    put(rom, 0x11C6E6, jmp(sym['ym_begin']))
    expect(rom, 0x11C736, bytes.fromhex('4cdf3fff46df4e75'), 'sound tick exit')
    put(rom, 0x11C736, jmp(sym['ym_end']))
    expect(rom, 0x11CC02, bytes.fromhex('4a3900ff83c0'), 'sound tick PCM part')
    put(rom, 0x11CC02, jmp(sym['ym_pcm']))
    expect(rom, 0x11CB5C, bytes.fromhex('48e71c803a3c0fff'), 'YM queue write')
    put(rom, 0x11CB5C, jmp(sym['ym_q']) + bytes.fromhex('4e71'))
    # ... and the restore after a sound effect visits only the set request bits
    expect(rom, 0x11CADC, jmp(sym['sound_scan']), 'sound restore scan')
    put(rom, 0x11CADC, jmp(sym['scan_fast']))
    # stage 1-2 sprite build ($B258): empty and off-screen slots straight to the next
    expect(rom, 0xB282, bytes.fromhex('300432077401'), 'stage 1-2 build slot loop top')
    put(rom, 0xB282, jmp(sym['spr12_top']))
    expect(rom, 0xB36A, bytes.fromhex('d8409e40da41d8fc003051ceff0c'), 'stage 1-2 build slot loop tail')
    put(rom, 0xB36A, jmp(sym['spr12_tail']))
    # stage 1-2 enemy pass ($69A2): the handler pick by one table, the hit-test step inlined
    expect(rom, 0x69CA, bytes.fromhex('300752401740'), 'stage 1-2 pass slot loop top')
    put(rom, 0x69CA, jmp(sym['op12_top']))
    expect(rom, 0x6BFC, bytes.fromhex('d8fc003051cf'), 'stage 1-2 pass next slot')
    put(rom, 0x6BFC, jmp(sym['op12_next']))
    expect(rom, 0x6B04, jmp(0x114CDA), 'stage 1-2 pass hit-test step')
    put(rom, 0x6B04, jmp(sym['op12_hit']))
    expect(rom, 0x69FA, bytes.fromhex('06030d050c04ff0807ff0900ffff0eff0102'), 'stage 1-2 pass type table')
    # waiting enemies off the screen: the handlers' answer without their register saves
    expect(rom, 0x44FE, bytes.fromhex('48e70f9e4a2c00046700046c'), 'type 1 handler (stages 1-2)')
    put(rom, 0x44FE, jmp(sym['t1_entry']))
    expect(rom, 0x11B1BC, bytes.fromhex('48e70f9e4a2c000467000818'), 'type 10 handler')
    put(rom, 0x11B1BC, jmp(sym['ta_entry']))
    # stage 3-6 enemy pass ($1055D4): as the stage 1-2 one
    expect(rom, 0x1055DA, bytes.fromhex('300752401740'), 'stage 3-6 pass slot loop top')
    put(rom, 0x1055DA, jmp(sym['op36_first']))
    expect(rom, 0x10583C, bytes.fromhex('427900ffc9d8d8fc003051cffd92'), 'stage 3-6 pass next slot')
    put(rom, 0x10583C, jmp(sym['op36_next']))
    expect(rom, 0x105790, jmp(0x114D50), 'stage 3-6 pass hit-test step')
    put(rom, 0x105790, jmp(sym['op36_hit']))
    expect(rom, 0x1055EA, jmp(0x114BF2), 'stage 3-6 pass type step')
    expect(rom, 0x114C22, b''.join(be16(v & 0xFFFF) for v in (6, 3, 13, 5, 12, 4, 16, 8, 7, 15, 9, 0, 11, 17, 14, -1, 1, 2, 10)),
           'stage 3-6 pass type table')
    expect(rom, 0x114C48, b''.join(be32(a) for a in (0x105764, 0x10576C, 0x10576C, 0x10589E, 0x1059C2, 0x105A5A, 0x105AD6,
                                                     0x105B40, 0x105B4A, 0x105976, 0x105942, 0x105902, 0x105B9E, 0x105BEE,
                                                     0x105C4E, 0x105C58, 0x105C6C, 0x105C62)), 'stage 3-6 pass handler table')
    expect(rom, 0x114D50, bytes.fromhex('082b00000006660c4ef9') + be32(sym['dragon_wtest']), 'stage 3-6 pass hit step')
    expect(rom, 0x10505C, bytes.fromhex('48e70f9e4a2c000467000436'), 'type 1 handler (stages 3-6)')
    put(rom, 0x10505C, jmp(sym['t1b_entry']))
    # the type-5 handler's slot copies unrolled
    expect(rom, 0x3448, bytes.fromhex('204c246b0010700b24d851c8fffc7003204924d851c8fffc48e70048'), 'type 5 copy in')
    put(rom, 0x3448, jmp(sym['t5_in']))
    expect(rom, 0x34B4, bytes.fromhex('204c700b20da51c8fffc700322da51c8fffc600c'), 'type 5 copy back')
    put(rom, 0x34B4, jmp(sym['t5_out']))
    expect(rom, 0x714C2, bytes.fromhex('204c700b24d851c8fffc700324d951c8fffc'), 'type 8 copy in')
    put(rom, 0x714C2, jmp(sym['t8_in']))
    expect(rom, 0x714E0, bytes.fromhex('204c700b20da51c8fffc700322da51c8fffc6004'), 'type 8 copy back')
    put(rom, 0x714E0, jmp(sym['t8_out']))
    # slot loops that test live (+4) then on the screen (+5), both to the next slot: on the screen
    # first (most live objects aren't), the same branches; the next instruction sets the flags again
    for a, wide in ((0x9C5A, 1), (0xA1BC, 1), (0x71D8E, 0), (0x106530, 1), (0x106C44, 1), (0x114588, 0),
                    (0x11525A, 0), (0x11C304, 1)):
        n = 8 if wide else 6
        t1, t2 = bytes(rom[a:a + n]), bytes(rom[a + n:a + 2 * n])
        if not (t1[0] == t2[0] == 0x4A and t1[1] == t2[1] and (t1[1] & 0xF8) == 0x28 and t1[2:4] == b'\x00\x04'
                and t2[2:4] == b'\x00\x05' and t1[4] == t2[4] == 0x67):
            sys.exit(f'unexpected bytes at {a:06X} (live / on-screen tests)')
        if wide:
            same = a + 6 + struct.unpack('>h', t1[6:8])[0] == a + 14 + struct.unpack('>h', t2[6:8])[0]
        else:
            same = a + 6 + struct.unpack('>b', t1[5:6])[0] == a + 12 + struct.unpack('>b', t2[5:6])[0]
        if not same:
            sys.exit(f'unexpected branches at {a:06X} (live / on-screen tests)')
        put(rom, a + 3, b'\x05')
        put(rom, a + n + 3, b'\x04')
    # the stage loops' $FF9600 -> $FF9800 copy unrolled
    for a in (0x698, 0x1048DC, 0x10ED24, 0x10FBFA, 0x110BD2, 0x11164E, 0x1177FA, 0x11886A, 0x118DD4, 0x1198EA):
        expect(rom, a, bytes.fromhex('41f900ff960043f900ff9800701f22d851c8fffc'), 'stage loop $FF9600 copy')
        put(rom, a, jsr(sym['copy9600']) + bytes.fromhex('600c'))
    # the HUD rows ($11AE4E): the same VDP writes, unrolled
    expect(rom, 0x11AE4E, bytes.fromhex('48e7808033fc8f0200c0000441f900ffd81023fc6408000300c00004303c001933d800c0000051c8fff8'
                                        '23fc660c000300c00004303c001533d800c0000051c8fff823fc6924000300c00004303c000433d800c00000'
                                        '51c8fff823fc6a24000300c00004303c000433d800c0000051c8fff823fc6494000300c0000441f900ffc5d0'
                                        '700e33d800c0000051c8fff84cdf01014e75'), 'HUD rows')
    put(rom, 0x11AE4E, jmp(sym['hud_rows']))
    # the multi-piece sprite builder ($705C8): the object's parts of the tests worked out once
    expect(rom, 0x7064C, bytes.fromhex('53473412d4519453064200 0f0c42010e6278'.replace(' ', '')), 'piece builder loop')
    put(rom, 0x7064C, jmp(sym['pieces8']))


RENDER_GATES = (0x9A0E, 0x105502, 0x106434, 0x10F3D2, 0x110368, 0x11130C, 0x111B1A)

def install_astaroth(rom, sym):
    # Astaroth (the final room): the arcade's handler (astaroth.c) for the port's
    # states 0 and 1, its 22-frame burst and sounds before the port's death,
    # and its shots moved as the arcade's projectile type $0A
    expect(rom, 0x111BB2, bytes.fromhex('7000102c0007'), 'Astaroth state dispatch')
    put(rom, 0x111BB2, jsr(sym['hook_ast']))
    expect(rom, 0x111DE8, bytes.fromhex('4a2c00086630'), 'Astaroth death entry')
    put(rom, 0x111DE8, jsr(sym['hook_ast_die']))
    expect(rom, 0x111E10, jsr(0xB942) + jsr(0xB7F2), 'Astaroth death sounds')
    put(rom, 0x111E10, b'\x4e\x71' * 6)
    expect(rom, 0x11B1C8, bytes.fromhex('0c2c000a000a660007e0'), 'type-10 handler type test')
    put(rom, 0x11B1C8, jsr(sym['hook_ast_shot']))
    expect(rom, 0x32EE, bytes.fromhex('0c2c0009000a6600004e'), 'shot pool pass type chain')
    put(rom, 0x32EE, jsr(sym['hook_pool10']))
    expect(rom, 0xAE9C, bytes.fromhex('0c2c0003000a6720'), 'shot pool builder type chain')
    put(rom, 0xAE9C, jsr(sym['hook_pool_draw']))
    # the final room's init loads Astaroth's art ($11192E -> $111F2E, tiles
    # $500-$54B, his 10000 score included) and then, as the stage inits it
    # was copied from, the fire wall ($10F97A) and the Satans' ($1104FC) over
    # it, so Astaroth was drawn from the Satans' tiles: neither load there
    # the display on at the end of the room's init, not in its plane loader (~30 frames of the last
    # stage's tiles under the room's planes before)
    expect(rom, 0x1119E0, bytes.fromhex('33fc816400c00004'), 'final room loader display on')
    put(rom, 0x1119E0, b'\x4e\x71' * 4)
    expect(rom, 0x111582, bytes.fromhex('4eb900103d104e75'), 'final room init end')
    put(rom, 0x111582, b'\x4e\xf9' + be32(sym['room_init_end']) + b'\x4e\x71')
    expect(rom, 0x111526, bytes.fromhex('4ebae4524ebaefd0'), "final room's fire wall and Satan art loads")
    put(rom, 0x111526, b'\x4e\x71' * 2 + bytes.fromhex('4eba0a02'))   # jsr $111F2E: Astaroth's again


def install_ending(rom, sym):
    """The end of the final room as the arcade's (ending.c, ending_glue.s)."""
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    # the ending the frame after Astaroth's removal: no 240-frame wait, no
    # 1,000 points, no sound in the final room (other rooms unchanged)
    for a in (0x10EA5A, 0x1174B2):      # two copies of the boss-removal routine
        expect(rom, a, bytes.fromhex('13fc000100ffdb0833fc00f000ffdb0a527900ffdb0e2f0c49f900ffb400'
                                     '303c0c094eb900007c1c285f4eb90000b9424e75'), 'room-end block')
        put(rom, a, jmp(sym['hook_room_end']))
    # the port's ending routine (each update of the final room) replaced
    expect(rom, 0x113916, bytes.fromhex('4a3900ff7fc2'), 'ending routine')
    put(rom, 0x113916, jmp(sym['hook_end']))
    # the text layer's sprites: the scene's, or none (not the last frame's)
    expect(rom, 0x1118BC, jsr(sym['clear_sat']) + b'\x4e\x71' * 4 + bytes.fromhex('33fcffff00ffb20c'),
           'final room text-mode sprites')
    put(rom, 0x1118BC, jsr(sym['hook_end_tspr']) + b'\x4e\x71' * 8)
    # after the final room's sprite build: the princess scene's sprites
    expect(rom, 0x111922, bytes.fromhex('4eba01f6') + jsr(0xC35E8), 'final room sprite build')
    put(rom, 0x111922, jsr(sym['hook_end_build']) + b'\x4e\x71' * 2)
    # the text upload after the VBlank: also the scene's tiles
    expect(rom, 0x1115D6, bytes.fromhex('4eba2528') + jsr(0x63FA), 'final room text upload')
    put(rom, 0x1115D6, jsr(sym['hook_end_vbl']) + b'\x4e\x71' * 2)
    # the game start's restore of score and lives: also the random, after the
    # second clear's restart
    expect(rom, 0x414, jsr(0x113AC4), 'restore after a restart')
    put(rom, 0x414, jsr(sym['hook_end_restore']))


def install_rowfast(rom, sym):
    """Row streaming in fewer cycles, the same bytes written (rowfast.s; Fixed 64): the collision ring's
    row fill ($938E) and each stage's row of plane entries after it."""
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    expect(rom, 0x938E, bytes.fromhex('48e70f007e01'), 'collision ring row fill')
    put(rom, 0x938E, jmp(sym['fast_maprow']))
    for a, name in ((0x986C, 'row_s124'), (0x11570E, 'row_s124'), (0x11AB02, 'row_s124'),
                    (0x104DF6, 'row_s3'), (0x110102, 'row_s5'), (0x1110B8, 'row_s6')):
        expect(rom, a - 6 if a != 0x986C else a - 4,
               jsr(0x938E) if a != 0x986C else bytes.fromhex('4ebafb24'), 'row fill call')
        expect(rom, a, bytes.fromhex('43f900ff0a00'), 'row entries loop')
        put(rom, a, jmp(sym[name]))


def install_terrain(rom, sym):
    """The collision ring written as the arcade writes its bg RAM (terrain.c, terrain_glue.s; Fixed 65):
    the streamers' ring fills ($9386 columns, $938E rows) write nothing; the camera update and the
    stage-start hold (pad.c stage_hold) write it."""
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    expect(rom, 0x9386, bytes.fromhex('48e70f007e00'), 'collision ring column fill')
    put(rom, 0x9386, bytes.fromhex('70204e75'))             # moveq #32,d0 / rts
    expect(rom, 0x938E, jmp(sym['fast_maprow']), 'collision ring row fill')
    put(rom, 0x938E, jmp(sym['maprow_noring']))
    expect(rom, 0x1043B4, bytes.fromhex('33fc005b00ffc3706106'), 'camera update end')
    put(rom, 0x1043B4, jsr(sym['ter_cam']) + b'\x4e\x71' * 2)
    # the stage draw's fill: pad.c stage_hold calls ter_fill in its first frame


def install_boxes(rom, sym):
    """The arcade's walk test against the objects' boxes in every stage loop (glue.s box_walk; Fixed 66)."""
    for a in (0x104AA6, 0x10EF06, 0x10FDB6, 0x110DB4, 0x1117FE, 0x118A54, 0x118F92, 0x119ADC):
        expect(rom, a, jsr(0x8138), 'ground step call')
        put(rom, a, jsr(sym['box_walk']))
    # the platform carry skips a jump's wind-up too (arthur.s carry_gate)
    for a in (0x9DFC, 0x10F602, 0x11A432, 0x11A650):
        expect(rom, a, bytes.fromhex('4a7900ff9410'), 'platform carry jump test')
        put(rom, a, jsr(sym['carry_gate']))


def install_burst(rom):
    """The crows' burst (type 1, frames 37-48 of $14B5B0/$14C576 and $239560/$23A526) the arcade's way round
    (Fixed 73): the arcade draws its enemy burst ($E85B) h-flipped whatever the side ($54); the port started
    the flipped set (node 43, frames 43-48) when the crow was right of Arthur and the unflipped one (node 37,
    frames 37-42: the mirror image) when left of him. Now node 43 always."""
    for a in (0x493C, 0x1052F4):        # stages 1-2, stages 3-6
        expect(rom, a - 8, bytes.fromhex('70003214b26b000463027002'), 'crow burst side test')
        put(rom, a, b'\x4e\x71')


def install_bossart(rom, sym):
    """The arcade's art the port lacked (bossart.c, art from mkart.py): the
    Satans' hovering poses, burst and star."""
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    # the Satan's draw: its frames and per-Satan pose buffers in tiles $500/$524
    expect(rom, 0x11086A, bytes.fromhex('4a2c0004670000ae'), 'Satan draw')
    put(rom, 0x11086A, jmp(sym['sat_draw_hook']))
    # its art load ($1104FC, every stage init that has it): then the buffers' state,
    # the score (to tiles $6D0) and the star ($5F4) in stages 5 and 6
    expect(rom, 0x11051A, bytes.fromhex('4cdf01034e75'), 'Satan art load end')
    put(rom, 0x11051A, jmp(sym['sat_load_tail']))
    # the type-6 shot draw: a Satan's shots as the star
    expect(rom, 0x11721C, bytes.fromhex('0c4200086400' + '0094'), 'type-6 shot frame check')
    put(rom, 0x11721C, jmp(sym['star_sel']) + b'\x4e\x71')
    # the opening: the arcade's graveyard, then the port's intro picture ($E0C's
    # data) on the arcade's frames (bossart.c intro_scene, in place of $E0C)
    expect(rom, 0xC46, bytes.fromhex('703a4eba7d9a4eba01be'), 'intro call')
    put(rom, 0xC48, jsr(sym['intro_hook']) + b'\x4e\x71')
    # after it, the HUD on black (opening.c intro_show at the display's start
    # after stage 1's bg init; intro_hold in pad.c stage_hold)
    expect(rom, 0x943C, bytes.fromhex('33fc816400c00004'), 'stage 1 bg init display on')
    put(rom, 0x943C, jsr(sym['intro_show']) + b'\x4e\x71')
    # the game start after the opening with the display on and the HUD shown
    # (opening.c stage_clear, intro_cram, bg_off)
    expect(rom, 0x2E2, bytes.fromhex('33fc810400c00004' '23fc4000000000c00004' '7000323c3fff23c000c0000051c9fff8'),
           'game start display off and VRAM clear')
    put(rom, 0x2E2, jsr(sym['stage_clear_hook']) + bytes.fromhex('6000') + (0x304 - 0x2EA).to_bytes(2, 'big'))
    expect(rom, 0x3B8, bytes.fromhex('23fcc000000000c00004' '4eba074e'), 'game start CRAM load')
    put(rom, 0x3B8, jsr(sym['cram_hook']) + b'\x4e\x71' * 4)
    expect(rom, 0x3C6, bytes.fromhex('23fc4000001000c00004'), 'VSRAM address after the CRAM load')
    put(rom, 0x3C6, jsr(sym['intro_cram_hook']) + b'\x4e\x71\x4e\x71')
    expect(rom, 0x940A, bytes.fromhex('33fc810400c00004'), 'bg init display off')
    put(rom, 0x940A, jsr(sym['bg_off_hook']) + b'\x4e\x71')
    expect(rom, 0xB470, bytes.fromhex('4a3900ffc57f660a4ebad398'), 'stage start music')
    put(rom, 0xB470, jmp(sym['music_hook']))
    expect(rom, 0xB12, bytes.fromhex('2f02524134010242'), 'VRAM copy')
    put(rom, 0xB12, jmp(sym['b12_tick']))
    expect(rom, 0x588, bytes.fromhex('4eba5e2a4eba5e6c'), 'stage start bg and HUD upload')
    put(rom, 0x588, jsr(sym['hud_flush_hook']) + b'\x4e\x71')
    # stage 5's skulls drawn as the arcade's (type 9 there), and both their and
    # the devils' deaths with the burst
    expect(rom, 0x107642, bytes.fromhex('0c420003'), 'type 9 frame count')
    put(rom, 0x107642, bytes.fromhex('0c42000e'))
    # the dragon's fire animated with the arcade's fireball (t9_frames 11-13)
    expect(rom, 0x107576, bytes.fromhex('39400002426c001e'), 'type 9 move: y, frame 0')
    put(rom, 0x107576, jsr(sym['fire_anim']) + b'\x4e\x71')
    expect(rom, 0x107522, bytes.fromhex('426c001e'), 'type 9 set-up: frame 0')
    put(rom, 0x107522, b'\x4e\x71' * 2)
    for at, old, new in ((0x10764E, 0x23CA3C, 't9_offs'), (0x107658, 0x23CA18, 't9_frames')):
        expect(rom, at, be32(old), 'type 9 frame tables')
        put(rom, at, be32(sym[new]))
    expect(rom, 0x11C15E, bytes.fromhex('0c39000100ffc512'), 'type 2 draw')
    put(rom, 0x11C15E, jmp(sym['pd_draw_hook']) + b'\x4e\x71')
    # the devils' frames 41-46 (the fireball carrier's $FD-$FF) after the port's 41
    for a in (0x11C256, 0x11C09E):
        reg = 0 if a == 0x11C256 else 2
        expect(rom, a, bytes([0xB0 | (reg << 1), 0x79]) + be32(0x10E9A6), 'devil frame count')
        put(rom, a, bytes([0xB0 | (reg << 1), 0x7C, 0x00, 47, 0x4E, 0x71]))
    expect(rom, 0x11C26E, bytes.fromhex('c0fc008041f90010d526d1c0'), 'devil frame art')
    put(rom, 0x11C26E, jsr(sym['pd_src_hook']) + b'\x4e\x71' * 3)
    # ... and the stage loops' copy of the upload ($10CDE2)
    expect(rom, 0x10CE00, bytes.fromhex('b07a1ba4'), 'devil frame count (2)')
    put(rom, 0x10CE00, bytes.fromhex('b07c002f'))
    expect(rom, 0x10CE16, bytes.fromhex('c0fc008041fa070ad1c0'), 'devil frame art (2)')
    put(rom, 0x10CE16, jsr(sym['pd_src_hook']) + b'\x4e\x71' * 2)
    expect(rom, 0x11C0A8, bytes.fromhex('d44245f90010d392343220' + '0045f90010d3e4d4c2'), 'devil frame entry')
    put(rom, 0x11C0A8, jsr(sym['pd_entry_hook']) + b'\x4e\x71' * 7)


def install_stage_end(rom, sym):
    """After a boss dies, the arcade's stage-end freeze (src_patch/stageend.s)."""
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    # the enemy pass cores (enemies, shots, their hits)
    for a, core, name in ((0x6974, 0x69A2, 'se_objpass'), (0x1055A4, 0x1055D4, 'se_objpass2')):
        expect(rom, a, b'\x4e\xba' + struct.pack('>h', core - a - 2) + bytes.fromhex('48e7009c'), 'enemy pass core')
        put(rom, a, jmp(sym[name]) + b'\x4e\x71')
    # the weapon pass, the item objects and their draw
    for a, old, name in ((0xBC26, 0x1158D0, 'se_wmove'), (0xC348C, 0x11677A, 'se_items'),
                         (0xC35E8, 0x11693E, 'se_items_draw')):
        expect(rom, a, jmp(old), name)
        put(rom, a, jmp(sym[name]))
    # stages 4-6's second table load keeps the second item object's pointer $FFCE18
    for a, table, name in ((0x10F1C8, 0x247C14, 'item_reload4'), (0x110166, 0x254414, 'item_reload5'),
                           (0x11111C, 0x25DBC4, 'item_reload6')):
        expect(rom, a, b'\x41\xf9' + be32(table), name)
        put(rom, a, jmp(sym[name]))
    # weapons are drawn by their on-screen flag +9 (se_wmove sets it), not +8
    expect(rom, 0x115960, bytes.fromhex('4a2c0008673c'), 'weapon draw test')
    put(rom, 0x115960, bytes.fromhex('4a2c0009673c'))
    # the spawner runs after the scroll in every loop, as the arcade's $E950
    expect(rom, 0x91E, jsr(0xA460), 'stage-1 spawner call')
    put(rom, 0x91E, jsr(sym['se_spawn']))
    for a in (0x104AD2, 0x10EF2E, 0x10FDDE, 0x110DDC, 0x1179FC, 0x118A80, 0x118FBE, 0x119B08):
        expect(rom, a, jsr(0x26DA), 'early spawner call')
        put(rom, a, b'\x4e\x71' * 3)
    expect(rom, 0x104AF0, bytes.fromhex('4ebaf890'), 'scroll call')
    expect(rom, 0x104B0C, jsr(0x525E), 'call after the scroll')
    put(rom, 0x104B0C, jsr(sym['se_525e_spawn']))
    for a in (0x10EF44, 0x10FDF4, 0x110DF2, 0x117A20, 0x118A98, 0x118FD6, 0x119B20):
        expect(rom, a, jsr(0x104382), 'scroll call')
        put(rom, a, jsr(sym['se_scroll_spawn']))
    # terrain map windows of stages 2-5: the arcade's cam/16 - 15 (src_patch/mapwin.s)
    for a, name, y_part, old in ((0x11A986, 'mw_stage2', 0x11A9B0, '3c3900ff9100e84e0c4600e8'),
                                 (0x104D16, 'mw_stage3', 0x104D34, '3c3900ff9100e84e0c460008'),
                                 (0x10F124, 'mw_stage4', None, '3c3900ff9100e84e0c4600e8'),
                                 (0x11001C, 'mw_stage5', 0x11003C, '3c3900ff9100e84e0c4601a8')):
        expect(rom, a, bytes.fromhex(old), 'map window ' + name)
        if y_part is None:
            put(rom, a, jmp(sym[name]))
        else:
            put(rom, a, jsr(sym[name]) + b'\x60' + bytes([y_part - (a + 8)]))
    # the collision ring's rows: cam y/16 - 5 .. + 26, as the arcade's (src_patch/mapwin.s mw_rows)
    expect(rom, 0x9394, bytes.fromhex('38003a017c1f'), 'collision fill rows')
    put(rom, 0x9394, jsr(sym['mw_rows']))
    # stage 1's weapons against the tombstones
    expect(rom, 0x102C56, bytes.fromhex('4eba18ee33fc004700ffcfb0'), 'weapon tombstone check')
    put(rom, 0x102C56, jsr(sym['se_wtomb']) + b'\x4e\x71' * 3)
    # the sprite builds hide the frozen enemies, shots and weapons; the
    # update start puts them back and takes weapon slot 0 for the key
    for a in RENDER_GATES:
        expect(rom, a, jsr(sym['render_gate']), 'render gate')
        put(rom, a, jsr(sym['se_rg']))
    expect(rom, 0x92A0, jmp(sym['render_gate1']), 'stage-1 render gate')
    put(rom, 0x92A0, jmp(sym['se_rg1']))
    expect(rom, 0x6938, jmp(sym['pace_hook']), 'update start')
    put(rom, 0x6938, jmp(sym['se_pace']))


def install_door2(rom, sym):
    """The stage-end door opening in its closed door's colours (stageend.s door_art): the kind-1 art at
    $A0700 is stage 1's ($A0000) with its colours moved for another line, which drew the opening door in other
    colours than the closed door beside it. Stage 2 (line 1: teal panels with orange edges and specks beside
    the grey closed door; 7 dark grey, 12 frame, 14 rivets): the fill 6 -> 7, the edges and frames 4, 10 -> 12,
    the rivets and specks 2, 3, 5 -> 14. Stage 5 (red; the closed door (1,1,1) with a (3,3,2) frame): 6 -> 4,
    4, 10 -> 10, 2, 3, 5 -> 13. Stage 6 (ochre): the same greys of its line, 6 -> 2, 4, 10 -> 10, 2, 3, 5 -> 13."""
    expect(rom, 0x8A550, bytes.fromhex('41f9000a0700'), 'door kind 1 art')
    put(rom, 0x8A550, jsr(sym['door_art']))
    src = rom[0xA0700:0xA0E00]
    for name, pairs in (('door2_art', ((6, 7), (4, 12), (10, 12), (2, 14), (3, 14), (5, 14))),
                        ('door5_art', ((6, 4), (4, 10), (10, 10), (2, 13), (3, 13), (5, 13))),
                        ('door6_art', ((6, 2), (4, 10), (10, 10), (2, 13), (3, 13), (5, 13)))):
        cmap = list(range(16))
        for a, b in pairs:
            cmap[a] = b
        a = sym[name]
        expect(rom, a, b'\x01' + bytes(0x6FF), name + ' (reserved)')
        put(rom, a, bytes(cmap[b >> 4] << 4 | cmap[b & 15] for b in src))


def install_crow_tdevil(rom, sym):
    """Crows (type 1), stage 2 window/tower devils (type 4), the stage 3 Red Arremers (crow.c, tdevil.c)."""
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    # crows, subtypes 3-5 ($44FE, stages 1 and 2): subtype 3 perches on random
    # timers before flying at Arthur, as the arcade's ($A725: $A755, then $A7DE);
    # only subtype 4 flies in from off the screen ($A812: $A72F). The port gave
    # subtype 3 the off-screen entry.
    expect(rom, 0x47FA, bytes.fromhex('0c2c000300066700'), 'crow subtype 3 entry')
    put(rom, 0x47FA, bytes.fromhex('0c2c000400066700'))
    # ... and its stage 2 hold-back (subtype 3 not set up while more than 512 px
    # right of the camera, $452C) goes: the arcade sets them up at once and they
    # wait for the on-screen flag
    expect(rom, 0x452C, bytes.fromhex('0c39000100ffc512661c'), 'stage 2 crow hold-back')
    put(rom, 0x452C, b'\x60\x24')
    # subtype 4 (stage 2's building crows) drawn from stage 2's crow frames:
    # the stage 2 build ($B152, records $14B5B0) has the crow's poses at 49-84,
    # stage 1's at 1-36 are empty there; subtype 3 took the 49-84 tables
    # ($4E904), subtype 4 stage 1's ($4E8F0, $4E8F6, its set-up's $1141D2), so
    # it flew invisible. Its set-up frames 13/19 -> 61/67, ...
    expect(rom, 0x1141D2, bytes.fromhex('000d0013'), 'crow subtype 4 set-up frames')
    put(rom, 0x1141D2, bytes.fromhex('003d0043'))
    # ... its flight start by facing (crow_fly_tab) ...
    expect(rom, 0x468E, bytes.fromhex('43f90004e8f6'), 'crow flight frames')
    put(rom, 0x468E, jsr(sym['crow_fly_tab']))
    # ... and the turn's frames: $4E8F0 for subtype 5 only (was: all but 3)
    expect(rom, 0x48B6, bytes.fromhex('0c2c000300066708'), 'crow turn frames')
    put(rom, 0x48B6, bytes.fromhex('0c2c000500066608'))
    # ... and, in the building, from their own art (the Big Man's bank is in: bmart.c crow_attr)
    expect(rom, 0xB21E, bytes.fromhex('3b6a00040004'), 'type 1 piece attribute (stages 1-2 build)')
    put(rom, 0xB21E, jsr(sym['crow_hook']))
    # their poses blue, as the arcade's building crows (its stepping-stone crows are red, as the port's): the crow
    # bank's pose tiles ($378-$397, ROM $14C176) with line 0's dark red 2 -> dark blue 9, red 3 -> blue 13 and the
    # head's blue 13 -> red 3
    src = rom[0x14C176:0x14C176 + 32 * 32]
    cmap = list(range(16)); cmap[2], cmap[3], cmap[13] = 9, 13, 3
    blue = bytes(cmap[b >> 4] << 4 | cmap[b & 15] for b in src)
    a = sym['crow_blue']
    expect(rom, a, b'\x01' + bytes(32 * 32 - 1), 'crow_blue (reserved)')
    put(rom, a, blue)
    # stage 2's type-4 devils: states 0 and 1 as the arcade's ($B146; tdevil.c)
    expect(rom, 0x107A5E, bytes.fromhex('7000102c00076700003c'), 'type 4 state dispatch')
    put(rom, 0x107A5E, jmp(sym['tdevil_entry']) + b'\x4e\x71\x4e\x71')
    # Red Arremers (type 5): the first state by subtype as the arcade's ($B66C:
    # subtype & 3, 0 -> 3), so subtype 0 (stage 3's after the checkpoint, which
    # follows Arthur into the dragon fight) starts at once ($B734) instead of
    # sleeping like subtype 1 until Arthur is within 48 px of its height
    expect(rom, 0x4278, bytes.fromhex('0c2c00020006670a197c0001000860000236197c000200086000022c'), 'Red Arremer first state')
    put(rom, 0x4278, bytes.fromhex('102c000602000003660270031940000860000234') + b'\x4e\x71' * 2)


def install_petite(rom, sym):
    """The Petite Devils (type 2, petite.c) and their fireball (the port's shot type 6)."""
    # states 0 and 1 of the type-2 handler as the arcade's ($A89C); 2 and 3 the port's
    expect(rom, 0x10C99A, bytes.fromhex('4ef90011c5c24e71'), 'type 2 handler')
    put(rom, 0x10C99A, b'\x4e\xf9' + be32(sym['petite_entry']) + b'\x4e\x71')
    # the shot type 6 set-up keeps a devil's fireball direction (no aim at Arthur)
    expect(rom, 0x72B6, bytes.fromhex('4eba018a19400018'), 'type 6 shot aim')
    put(rom, 0x72B6, jsr(sym['petite_shot_aim']) + b'\x4e\x71')
    # ... and moves it at the arcade's shot-8 speeds
    expect(rom, 0x72F2, bytes.fromhex('43f900029238'), 'type 6 shot speeds')
    put(rom, 0x72F2, jsr(sym['petite_shot_vel_sel']))
    # its death in stages 4 and 5 ($11AFEA): the arcade's sound $14 ($79B5 = $B7B2,
    # as stage 2's death $11BC0A has it) and 21 frames before the removal (port 36)
    expect(rom, 0x11AFF0, bytes.fromhex('4eb90000b7f2397c00240024'), 'type 2 death')
    put(rom, 0x11AFF0, bytes.fromhex('4eb90000b7b2397c00150024'))
    # stage 5's skulls (type 9): the arcade's ($CC45, skull.c) in states 0 and 1
    expect(rom, 0x110452, bytes.fromhex('4a2c00046748'), 'type 9 entry')
    put(rom, 0x110452, b'\x4e\xf9' + be32(sym['skull_entry']))
    # ... and stage 6's, their pieces from the cache
    expect(rom, 0x1076B6, bytes.fromhex('3b6a00040004'), 'type 9 piece attribute')
    put(rom, 0x1076B6, jsr(sym['skull_hook']))
    assert sym['cr_used'] == sym['cr_build'] + 2, 'skull_hook reaches cr_used from cr_build'
    # the spawner: a record makes its enemy once a life (arcade $EB08)
    expect(rom, 0x71AAE, bytes.fromhex('7000102d000d'), 'spawn record type')
    put(rom, 0x71AAE, jsr(sym['spawn_once']))
    # stage 3's fire towers fire
    expect(rom, 0x106872, bytes.fromhex('197c00200029'), 'tower mouth step')
    put(rom, 0x106872, b'\x4e\xf9' + be32(sym['pillar_fire']))


SLOT_COPIES = (0x9180, 0x98FE, 0x104E90, 0x10F1D4, 0x110172, 0x111128, 0x111A82)


def install_slot_fraction(rom, sym):
    """The seven stage inits' copy of the prebuilt enemy slot image keeps each slot's x/y fraction
    (slotfrac.s; the arcade's stage/life start $6DA5 leaves them)."""
    for a in SLOT_COPIES:
        expect(rom, a, bytes.fromhex('303c01df22d851c8fffc'), 'slot image copy')
        put(rom, a, b'\x4e\xb9' + be32(sym['slot_copy']) + b'\x4e\x71\x4e\x71')


def install_big_man(rom):
    """Big Men (type 10, stages 2 and 5; handler $11B1BC, arcade $CF36): the arcade's size class 3 (its
    on-screen box, $8E67, wakes them; its floor probe $8CA7 at y - 16) in every stage; the port set class 10
    outside stage 2 and probed with its own box at y - 32 ($14E82 = class 10's)."""
    expect(rom, 0x11BA2A, bytes.fromhex('197c000a0019'), 'Big Man size class')
    put(rom, 0x11BA2C, b'\x00\x03')
    expect(rom, 0x11B7A6, bytes.fromhex('49f900014e82'), 'Big Man floor probe box')
    put(rom, 0x11B7A8, be32(0x6D612))       # the port's class 3 entry (8, 16, 32) = the arcade's $8DB2
    # and without the port's stage 2 stand-ins for that probe: Big Men kept to x 5200-5808 and turned there
    # ($11B746), and a floor assumed there when the probe found none ($11B7D0)
    expect(rom, 0x11B746, bytes.fromhex('0c39000100ffc512663c'), 'Big Man stage 2 clamp')
    put(rom, 0x11B746, b'\x60\x44')
    expect(rom, 0x11B7D0, bytes.fromhex('0c39000100ffc5126626'), 'Big Man stage 2 floor')
    put(rom, 0x11B7D0, b'\x60\x2e')


def install_win_chan(rom, sym):
    """Stage 2's third window region (bossart.c, Fixed 79): before the object-art streamer
    ($11692E, reached through $C35D8 from every stage loop) its tiles go back to the streamer's
    channels 2 and 4 when their objects want them."""
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    expect(rom, 0xC35D8, jmp(0x11692E) + b'\x4e\x71', 'object-art streamer entry')
    put(rom, 0xC35D8, jmp(sym['win_chan_hook']))


def install_big_man_edge(rom, sym):
    """Big Men at a floor's edge (bigman.s; arcade $D0A4, $D047, $D144, $D13B): the facing of the first step
    over an edge kept (+38, +37) until a floor is found, a turn on the next check when walking, the back-off
    toward Arthur once (+39) or standing still when facing him; the port rewrote +38 at every step, turned on
    every second check (+39 a count) and walked on over the edge when facing Arthur."""
    jmp = lambda a: b'\x4e\xf9' + be32(a)
    expect(rom, 0x11B800, bytes.fromhex('196c00180026197c00010025546c0002'), 'Big Man no floor')
    put(rom, 0x11B800, jmp(sym['bm_nofloor']))
    expect(rom, 0x11B35C, bytes.fromhex('4a2c00256728522c00270c2c00020027'), 'Big Man walk turn')
    put(rom, 0x11B35C, jmp(sym['bm_turn0']))
    expect(rom, 0x11B4A0, bytes.fromhex('4a2c0025673c3014b06b00046216'), 'Big Man back-off')
    put(rom, 0x11B4A0, jmp(sym['bm_turn1']))
    # Arthur out of its height range in sub-state 1 ($D13B): the arcade clears $15 (+39), not $F (+37)
    expect(rom, 0x11B490, bytes.fromhex('422c0025426c0008'), 'Big Man sub-state 1 exit')
    # the type-10 builder: the flames' half swap (Fixed 21) made in the final room only, so the Big Men are
    # drawn whole again (records at $125620 via $123B3E as the original's)
    for f in range(1, 31):
        a = 0x125620 + struct.unpack('>h', rom[0x123B3E + 2 * f:0x123B40 + 2 * f])[0]
        expect(rom, a, b'\x00\x04', 'type 10 frame pieces')
        expect(rom, a + 2, b'\xff\xf0', 'type 10 frame first piece x')
    expect(rom, 0xAFB2, bytes.fromhex('3412d4519453'), 'type 10 piece x')
    put(rom, 0xAFB2, jsr(sym['bm_piece_x']))
    # stage 5's Big Men drawn from their own art (bmart.c: the poses in VRAM slots stage 5 doesn't use)
    expect(rom, 0xAFF4, bytes.fromhex('3b6a00040004'), 'type 10 piece attribute')
    put(rom, 0xAFF4, jsr(sym['bm_attr_hook']))
    # ... and their shots (shot type 3, $B042; bmart.c bm_shot_attr: four pieces in tiles stage 5 leaves free)
    expect(rom, 0xB118, bytes.fromhex('3b6a00040004'), 'type 3 shot piece attribute')
    put(rom, 0xB118, jsr(sym['bm_shot_hook']))
    # stage 2's stepping stones in their arcade art (bossart.c stone_load, bigman.s stone_attr)
    expect(rom, 0xA226, bytes.fromhex('3b790014c9b40004'), 'type-4 platform attribute')
    put(rom, 0xA226, jsr(sym['stone_attr']) + bytes.fromhex('4e71'))
    # Big Men have the arcade's 10 hit points in stages 2 and 5 ($CF36's +$26); the port gave them only in stage 2
    # (and 0 in stage 5: no hit killed them). Now every stage but the final room, whose type 10 are its flames.
    expect(rom, 0x11BA30, bytes.fromhex('0c390001' '00ffc512' '660c'), 'Big Man hit points stage test')
    put(rom, 0x11BA30, bytes.fromhex('0c390006' '00ffc512' '670c'))
    put(rom, 0x11B493, b'\x27')
    # a hit stops them for 6 frames in every stage, as the arcade's ($CFA6: the hit flag -$E -> sub-state 3,
    # $CFCA); the port's (+6 -> sub-state 3, $11B606) ran in stage 2 only, so stage 5's walked on through
    # every hit. Now every stage but the final room, as their hit points.
    expect(rom, 0x11B9DE, bytes.fromhex('0c390001' '00ffc512' '6628'), 'Big Man hit pause stage test')
    put(rom, 0x11B9DE, bytes.fromhex('0c390006' '00ffc512' '6728'))
    # their animations ($11B822: d0 = the animation, 0 walk, 2 and 4 the pauses, 6 the throw, 8 the throw
    # down, 10 hit; start table $1237E0, a facing-right and a facing-left word each). The picker took the
    # table's byte offset as d0 + 2 * side, half of what its callers count in: only the walk was its own,
    # the throw was a pause of the other facing (and kept on while it walked), the throw down and the
    # pauses the wrong poses. Now 2 * (d0 + side). The hit ($11B618, $11B624) turned the facing round and
    # back around its pick to land on a pose of its facing; with the right entry it keeps its facing.
    expect(rom, 0x11B822, bytes.fromhex('7200122c001802410001d241d041'), 'Big Man animation picker')
    put(rom, 0x11B822, bytes.fromhex('7201' 'c22c0018' 'd041' 'd040' '4e714e71'))   # moveq #1,d1 / and.b 24(a4),d1 / add.w d1,d0 / add.w d0,d0
    for a in (0x11B618, 0x11B624):
        expect(rom, a, bytes.fromhex('0a2c00010018'), 'Big Man hit facing swap')
        put(rom, a, bytes.fromhex('4e714e714e71'))
    # their shots (shot type 3, pool pass $ACB8; arcade projectile type 3, $FEBE: move, animate, the range test
    # $8F62 only): the port also took one out after 120 frames (+33)
    expect(rom, 0xAD4C, bytes.fromhex('532c00216772'), 'type 3 shot life')
    put(rom, 0xAD4C, bytes.fromhex('4e714e714e71'))


VERSION = 'V0.8.6 ALPHA'         # the features build's, in its header (src_patch/common.h)

FRAME = 0x200                  # 32x32 4bpp, 16 tiles column-major
MAXIMO_A = 0x109E2             # bank A: boot-time copy of A0..A10, loaded to VRAM $6000
MAXIMO_B = 0x41000             # bank B: B0..B64 = $41000..$491FF
# In play the frame for pose p is DMA'd to VRAM $6000 from the long at $2B234 + 8p
# ($68B2). Poses 0..82 read $40000..$49000: A0-A4, A7-A9 live at $40000..$40E00
# (A5/A6 are poses 5/6 = A3/A2 again) and A10 *is* $41000, i.e. B0's slot.
# Poses 83..96 ($49200..$4A000) are the frog. The intermission uses its own table
# at $8AAD4 -> $C0000.. with copies of the walks, plus $C0200 (fist raised, no
# helmet), which exists only there: bank C.
STREAM_A = {0: 0x40000, 1: 0x40200, 2: 0x40400, 3: 0x40600, 4: 0x40800,
            7: 0x40A00, 8: 0x40C00, 9: 0x40E00, 10: 0x41000}
INTERMISSION = [('A', 0, 0xC0400), ('A', 1, 0xC0600), ('A', 2, 0xC0800),
                ('A', 3, 0xC0A00), ('A', 4, 0xC0C00), ('B', 9, 0xC0E00),
                ('B', 41, 0xC1000), ('B', 42, 0xC1200), ('B', 43, 0xC1400),
                ('B', 44, 0xC1600)]
BANK_C = [0xC0200]



def install_hud(rom, sym):
    """The continue countdown as the arcade's: 10 to 01 on its own line (src_patch/hud.s)."""
    expect(rom, 0x62CA, bytes.fromhex('33fc003900ffc596'), 'continue count start')
    put(rom, 0x62CA, bytes.fromhex('33fc003a00ffc596'))
    expect(rom, 0x630A, bytes.fromhex('70003039 00ffc594 80fc0040 0c400009 63027009 06400030'.replace(' ', '')), 'continue digit')
    put(rom, 0x630A, jsr(sym['cont_digit']) + b'\x60' + bytes([0x6322 - 0x6312]) + b'\x4e\x71' * 8)
    expect(rom, 0x11D260, bytes.fromhex('7000303900ffc596044000300640825032003 3c100c000004cdf010f'.replace(' ', '')), 'continue digit draw')
    put(rom, 0x11D260, jsr(sym['cont_draw']) + b'\x4e\x71' * 9)
    # the camera doesn't climb while Arthur is airborne (the arcade's <$99; hud.s cam_air)
    expect(rom, 0x104392, bytes.fromhex('177900ffc3240001'), 'camera airborne flag')
    put(rom, 0x104392, jsr(sym['cam_air']) + b'\x4e\x71')
    # a restart keeps Arthur's live sub-pixel fraction (the arcade sets only the integer bytes)
    for a, name, off in ((0x103E98, 'frac_x', '0030'), (0x103EA6, 'frac_y', '0034')):
        expect(rom, a, bytes.fromhex('02ac000000ff' + off), 'restart fraction mask')
        put(rom, a, jsr(sym[name]) + b'\x4e\x71')
    # the map after a death: 302 frames from the death sequence's end to play, as the arcade's (it set up
    # in 3 frames, the arcade's in 2, then both count 300)
    expect(rom, 0x113B8A, bytes.fromhex('33fc012c00ffc590'), 'map duration')
    put(rom, 0x113B8A, bytes.fromhex('33fc012b00ffc590'))
    # stage 4's fire pillars (type 14) step when (counter + 1) & 31 = 0, all together, as the arcade's
    # ($DE5E: LDB <$21 / INCB / ANDB #$1F); the port added the slot counter, staggering them by slot
    expect(rom, 0x10F774, bytes.fromhex('102b0006d02b0007'), 'type-14 step timing')
    put(rom, 0x10F774, bytes.fromhex('102b000652004e71'))
    # ... and at the step the animation's first size class is set at once ($DE77-$DE89: JSR $8EBF), not 2 frames
    # later with the timer's first read (pillar.s)
    expect(rom, 0x10F7C4, bytes.fromhex('303900248baa3940001c3940001e197c0002001a'), 'type-14 step restart')
    put(rom, 0x10F7C4, jsr(sym['pillar_step']) + b'\x4e\x71' * 7)
    # the VBlank handler also latches pad presses between updates (hud.s vb_isr)
    expect(rom, 0x78, be32(0x113E56), 'VBlank vector')
    put(rom, 0x78, be32(sym['vb_isr']))

def install_maximo(rom, art_dir):
    """Replace Arthur's sprite frames with art/maximo/maximo_bank{A,B,C}.bin (same
    layout and palette; exported by art/maximo_options/src/export.py or the editor)
    everywhere the game reads them. Bank B is 65 frames (last = boxer-left
    crouch-throw at $49000); an older 64-frame file leaves that frame as Arthur's.
    Bank C (intermission-only frames) is optional."""
    a = open(art_dir + '/maximo_bankA.bin', 'rb').read()
    b = open(art_dir + '/maximo_bankB.bin', 'rb').read()
    try:
        c = open(art_dir + '/maximo_bankC.bin', 'rb').read()
    except FileNotFoundError:
        c = None
        print('no maximo_bankC.bin; the intermission fist-raised pose stays Arthur')
    if c is not None and len(c) != len(BANK_C) * FRAME:
        sys.exit(f'maximo_bankC.bin is {len(c)} bytes, expected {len(BANK_C) * FRAME}')
    if len(a) != 11 * FRAME:
        sys.exit(f'maximo_bankA.bin is {len(a)} bytes, expected {11 * FRAME}')
    if len(b) in (72 * FRAME, 73 * FRAME):
        # the co-op layout (tools/maximo_editor/sheet_to_bins.py): 72 or 73 frames from
        # $40000; the first 8 repeat bank A (A0-A4, A7-A9), so B0 is frame 8
        b = b[8 * FRAME:]
    if len(b) not in (64 * FRAME, 65 * FRAME):
        sys.exit(f'maximo_bankB.bin is {len(b)} bytes, expected {65 * FRAME} (or 72 frames from $40000)')
    if len(b) == 64 * FRAME:
        print('maximo_bankB.bin has 64 frames; B64 ($49000) stays Arthur')
    fa = lambda k: a[k * FRAME:(k + 1) * FRAME]
    fb = lambda k: b[k * FRAME:(k + 1) * FRAME]
    for dup, src in ((5, 3), (6, 2)):
        if fa(dup) != fa(src):
            print(f'warning: A{dup} differs from A{src}; the game only shows A{src}')
    if fb(0) != fa(10):
        print('warning: B0 differs from A10; they share $41000, A10 is used')
    put(rom, MAXIMO_A, a)
    put(rom, MAXIMO_B, b)
    for k, addr in STREAM_A.items():
        put(rom, addr, fa(k))
    for bank, k, addr in INTERMISSION:
        put(rom, addr, fa(k) if bank == 'A' else fb(k))
    if c is not None:
        for k, addr in enumerate(BANK_C):
            put(rom, addr, c[k * FRAME:(k + 1) * FRAME])


def main(src, dst, features=None, maximo=None):
    rom = bytearray(open(src, 'rb').read())
    if len(rom) != SRC_SIZE:
        sys.exit(f'input is {len(rom):#x} bytes, expected {SRC_SIZE:#x}')
    if struct.unpack('>H', rom[0x18E:0x190])[0] != SRC_SUM:
        sys.exit('input header checksum is not EE66; wrong input ROM?')
    rom += b'\xff' * (OUT_SIZE - len(rom))

    # --- stub area -------------------------------------------------------
    stubs = bytearray()

    def stub(code):
        addr = PATCH_BASE + len(stubs)
        stubs.extend(code)
        if len(stubs) & 1:
            stubs.append(0x4E)          # never executed, keeps alignment
            stubs.append(0x71)
        return addr

    # move.w #0,$C00000 ; rts   (write-only, same flags as clr.w)
    vdp_zero_w = stub(b'\x33\xfc' + be16(0) + be32(0xC00000) + b'\x4e\x75')
    # move.l #0,$C00000 ; rts
    vdp_zero_l = stub(b'\x23\xfc' + be32(0) + be32(0xC00000) + b'\x4e\x75')
    # tst.w $C00004 ; lea $FF0000,a0 ; rts
    boot_vdp = stub(b'\x4a\x79' + be32(0xC00004) +
                    b'\x41\xf9' + be32(0xFF0000) + b'\x4e\x75')
    # move.w #$100,$A11200 ; jmp z80_busreq_wait ($11CD24, preserves d0, rts)
    z80_unreset = stub(b'\x33\xfc' + be16(0x100) + be32(0xA11200) +
                       b'\x4e\xf9' + be32(0x11CD24))

    # --- 1. VDP data-port read-modify-write ------------------------------
    for a in CLR_W:
        expect(rom, a, b'\x42\x79' + be32(0xC00000), 'clr.w $C00000')
        put(rom, a, jsr(vdp_zero_w))
    for a in CLR_L:
        expect(rom, a, b'\x42\xb9' + be32(0xC00000), 'clr.l $C00000')
        put(rom, a, jsr(vdp_zero_l))

    # --- 2. clear VDP pending-command latch at boot -----------------------
    # (with --features, hook_ramclear takes this site over and does the same)
    expect(rom, 0x28E, b'\x41\xf9' + be32(0xFF0000), 'boot lea $FF0000,a0')
    put(rom, 0x28E, jsr(boot_vdp))

    # --- 3. re-wait for Z80 BUSACK after reset release --------------------
    expect(rom, 0x11C66E, b'\x33\xfc\x01\x00\x00\xa1\x12\x00', 'Z80 unreset')
    put(rom, 0x11C66E, jsr(z80_unreset) + b'\x4e\x71')

    # --- 4. attract overlay cache ------------------------------------------
    # The overlay code caches which overlay's tiles are in VRAM ($FF86A0 kind,
    # $FF86A2 segment). The demo-death restart paths `jmp $2CC` re-run VRAM init
    # (overwriting the logo tiles) but keep RAM, so the stale cache made the logo
    # draw with wrong tiles. Invalidate it first, as the $638C path already does.
    # move.w #-1,$FF86A0 ; jmp $2CC
    reinit = stub(b'\x33\xfc' + be16(0xFFFF) + be32(0xFF86A0) +
                  b'\x4e\xf9' + be32(0x2CC))
    for a in (0x113A06, 0x113E1E):
        expect(rom, a, b'\x4e\xf9' + be32(0x2CC), 'jmp $2CC')
        put(rom, a, b'\x4e\xf9' + be32(reinit))

    # --- 5. blink routine vs. death animation ------------------------------
    # replaces `move.w 12(a4),14(a4)`; copies only animations that have a
    # frame in the $4A77E table (terminators like $0B map to $FFFF)
    blink_copy = stub(bytes.fromhex(
        '48e78080'          # movem.l d0/a0,-(sp)
        '302c000c'          # move.w  12(a4),d0
        '0c400061'          # cmpi.w  #97,d0
        '6414'              # bcc.s   out
        'd040'              # add.w   d0,d0
        '41f90004a77e'      # lea     $4A77E,a0
        '4a700000'          # tst.w   0(a0,d0.w)
        '6b06'              # bmi.s   out
        '396c000c000e'      # move.w  12(a4),14(a4)
        '4cdf0101'          # out: movem.l (sp)+,d0/a0
        '4e75'))            # rts
    expect(rom, 0x5E4A, b'\x39\x6c\x00\x0c\x00\x0e', 'blink anim copy')
    put(rom, 0x5E4A, jsr(blink_copy))

    assert len(stubs) <= 0x100
    put(rom, PATCH_BASE, stubs)

    if features:
        install_features(rom, features)
    if maximo:
        install_maximo(rom, maximo)

    # --- 6. header ----------------------------------------------------------
    # the features build is Mega Ghosts'n Goblins (src_patch/common.h VERSION)
    title = (b"MEGA GHOSTS'N GOBLINS " + VERSION.encode() if features else b"GHOSTS'N GOBLINS").ljust(48)
    put(rom, 0x120, title)
    put(rom, 0x150, title)
    put(rom, 0x1A0, be32(0) + be32(OUT_SIZE - 1))
    put(rom, 0x1B0, b' ' * 0x40)               # no SRAM, no modem, blank memo
    if features:
        # 8 KiB battery SRAM on odd bytes at $200001, switched in via $A130F1
        put(rom, 0x1B0, b'RA\xf8\x20' + be32(0x200001) + be32(0x203FFF))
    words = struct.unpack('>%dH' % ((OUT_SIZE - 0x200) // 2), rom[0x200:])
    put(rom, 0x18E, be16(sum(words) & 0xFFFF))

    open(dst, 'wb').write(rom)
    print(f'wrote {dst}: {len(rom):#x} bytes, checksum '
          f'{struct.unpack(">H", rom[0x18E:0x190])[0]:04X}')


if __name__ == '__main__':
    args = sys.argv[1:]
    opts = {}
    for flag in ('--features', '--maximo'):
        if flag in args:
            i = args.index(flag)
            opts[flag[2:]] = args[i + 1]
            del args[i:i + 2]
    if len(args) != 2:
        sys.exit('usage: patch_gng.py <input.bin> <output.bin> '
                 '[--features src_patch/build] [--maximo art/maximo]')
    main(args[0], args[1], **opts)
