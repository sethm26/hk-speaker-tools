#!/usr/bin/env python3
"""Rebuild the 'night' edits of profiles/onyx-studio-8-d8c5c2a.json from your own backup.

  build_night.py BACKUP.bin      prints the edits as JSON; reads the file only

This is the source of the Night patch: the band gains and the Thumb-2 code written to blank
flash. Change NIGHT to tune the preset, run this on your backup, and paste the output into the
profile's "edits" (or a new patch next to it). tests/test_tools.py checks that the profile's
code bytes match cave_code() here.

Patches (flash offsets):
  slot 1 EQ gains  0x1C28C8 block   DSP's second EQ preset becomes "Night" (cuts only)
  DSP 0x5002227C   0x18C63C         command 0xF ("treble level", never sent) -> EQ-mode switch
  stub 0x0C0C9250  0xC9250          empty Bluetooth+Vol+ click handler -> branch to new code
  new code         0x3E8000         toggles a RAM byte, sends command 0xF, shows LED pattern
"""
import json, struct, sys

CODE_BASE = 0x0C000000          # the alias the main processor executes from
SLOT1 = 0x1C28C8                # DSP EQ preset slot 1 (880 bytes)
NIGHT = {3: 6.0, 4: 2.0, 5: 1.0, 9: 2.0, 10: 1.0, 12: 1.5, 13: 1.5}   # main-EQ band -> gain dB
DSP_INSN = 0x18C63C
STUB = 0xC9250
CAVE = 0x3E8000
SENDER = 0x33B64                # main processor -> DSP command sender
INDICATE = 0xC848C              # app_status_indication_set(id): LED pattern
FLAG = 0x340B43E1               # RAM byte: last byte of the hotel-mode USB setup buffer
LED_NIGHT, LED_STOCK = 0x38, 0x39


def bl(at, target, link=True):
    off = target - (at + 4)
    assert -(1 << 24) <= off < (1 << 24) and off % 2 == 0
    s = (off >> 24) & 1
    i1, i2 = (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (~i1 ^ s) & 1, (~i2 ^ s) & 1
    hw1 = 0xF000 | (s << 10) | ((off >> 12) & 0x3FF)
    hw2 = (0xD000 if link else 0x9000) | (j1 << 13) | (j2 << 11) | ((off >> 1) & 0x7FF)
    return struct.pack("<HH", hw1, hw2)


def h(*hw):
    return struct.pack(f"<{len(hw)}H", *hw)


def cave_code():
    a = CODE_BASE + CAVE
    c = bytearray()
    c += h(0xB510)                    # push {r4, lr}
    c += h(0xB084)                    # sub sp, #16
    lit_at = len(c)
    c += h(0x4B00)                    # ldr r3, [pc, #lit]   (patched below)
    c += h(0x781C)                    # ldrb r4, [r3]
    c += h(0x2201, 0x4054, 0x4014)    # movs r2,#1 ; eors r4,r2 ; ands r4,r2
    c += h(0x701C)                    # strb r4, [r3]
    c += h(0x220F)                    # movs r2, #0xf      DSP command type 0xF
    c += h(0x4668, 0x7002)            # mov r0, sp ; strb r2, [r0]
    c += h(0x9401)                    # str r4, [sp, #4]   value = new preset (0 stock, 1 night)
    c += h(0x2100, 0x9102, 0x9103)    # movs r1,#0 ; str r1,[sp,#8] ; str r1,[sp,#12]
    c += bl(a + len(c), CODE_BASE + SENDER)
    c += h(0x2C00, 0xBF14)            # cmp r4, #0 ; ite ne
    c += h(0x2000 | LED_NIGHT, 0x2000 | LED_STOCK)   # movne r0,#0x38 ; moveq r0,#0x39
    c += bl(a + len(c), CODE_BASE + INDICATE)
    c += h(0xB004, 0xBD10)            # add sp, #16 ; pop {r4, pc}
    while len(c) % 4:
        c += h(0xBF00)                # nop
    lit = len(c)
    c += struct.pack("<I", FLAG)
    imm = (lit - ((lit_at + 4) & ~3)) // 4
    assert 0 <= imm < 256
    struct.pack_into("<H", c, lit_at, 0x4B00 | imm)
    return bytes(c)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    d = open(sys.argv[1], "rb").read()
    assert b"REV_INFO=d8c5c2a:best2600w_mbox" in d[0x301000:0x302000], "not the d8c5c2a build"
    patches = []

    def add(off, new, note):
        old = d[off:off + len(new)]
        patches.append({"addr": hex(off).upper().replace("0X", "0x"), "old": old.hex(), "new": new.hex(), "note": note})

    for band, gain in NIGHT.items():
        off = SLOT1 + 28 + 16 * band + 4
        cur = struct.unpack_from("<f", d, off)[0]
        assert gain <= cur, (band, gain, cur)
        add(off, struct.pack("<f", gain), f"Night EQ: main band {band} gain {cur:+.1f} -> {gain:+.1f} dB")
    assert d[DSP_INSN:DSP_INSN + 4] == bytes.fromhex("011100e3"), "DSP instruction is not movw r1,#0x101"
    add(DSP_INSN, bytes.fromhex("301000e3"), "DSP: unused command 0xF now sets the EQ mode (movw r1,#0x30)")
    assert d[STUB:STUB + 4] == bytes.fromhex("704700bf"), "button stub is not bx lr; nop"
    add(STUB, bl(CODE_BASE + STUB, CODE_BASE + CAVE, link=False),
        "Bluetooth + Volume + click handler (empty) now branches to the new code")
    code = cave_code()
    assert d[CAVE:CAVE + 0x1000] == b"\xff" * 0x1000, "code area is not blank"
    add(CAVE, code, "New code in blank flash: toggle the preset, send DSP command 0xF, show the light pattern")
    print(json.dumps(patches, indent=1))


if __name__ == "__main__":
    main()
