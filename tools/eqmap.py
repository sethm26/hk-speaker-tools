#!/usr/bin/env python3
"""Decode the Onyx Studio 8 EQ from a flash dump. Read-only; never opens the speaker.
usage: eqmap.py DUMP.bin [curve.csv]"""
import cmath, math, struct, sys
FS = 48000
SLOTS = {"active": 0x1C21E8, "mode0": 0x1C2558, "mode1": 0x1C28C8}
TYPES = {0: "off", 2: "high-pass", 6: "low-pass", 11: "bell", 16: "high shelf", 17: "low shelf"}
BANKS = [("Main EQ (L+R)", 28, 16), ("Tweeter crossover", 284, 1), ("Woofer crossover", 300, 1),
         ("Tweeter EQ", 460, 10), ("Woofer EQ", 620, 10)]


def bank(d, slot, off, n):
    return [struct.unpack_from("<4f", d, SLOTS[slot] + off + 16 * i) for i in range(n)]


def resp(b, f):
    """Response of one filter, using the formulas in the DSP's design routine (0x50019708)."""
    fc, g, q, t = b[0], b[1], b[2], int(b[3])
    if t == 0:
        return 1
    k, a = 1 / math.tan(math.pi * fc / FS), 10 ** (g / 20)
    s = 1j * math.tan(math.pi * f / FS) * k          # normalised analogue frequency
    if t == 2:
        return s * s / (s * s + s / q + 1)
    if t == 6:
        return 1 / (s * s + s / q + 1)
    if t == 11:
        qq = q * a if a < 1 else q
        return (s * s + s * a / qq + 1) / (s * s + s / qq + 1)
    r = math.sqrt(a) if a > 1 else 1
    c = math.sqrt(1 / a) if a <= 1 else 1
    if t == 17:                                       # low shelf
        return ((s * s + s * r / q + a) / (s * s + s / q + 1)) if a > 1 else ((s * s + s / q + 1) / (s * s + s * c / q + 1 / a))
    if t == 16:                                       # high shelf
        return ((a * s * s + s * r / q + 1) / (s * s + s / q + 1)) if a > 1 else ((s * s + s / q + 1) / (s * s / a + s * c / q + 1))
    raise ValueError(t)


def db(x):
    return 20 * math.log10(max(abs(x), 1e-9))


def chain(bands, f):
    r = 1
    for b in bands:
        r *= resp(b, f)
    return r


def room(d):
    p = d[0x3F2002:0x3F2002 + 0x100C]
    ident, size, crc = struct.unpack("<III", p[:12])
    x = 0
    for w in struct.unpack("<1024I", p[12:]):
        x ^= w
    return d[0x3F2000] == 0x66 and p[:4] == b"0DMH" and x == crc, struct.unpack("<1024f", p[12:])


if __name__ == "__main__":
    d = open(sys.argv[1], "rb").read()
    s = [d[o:o + 880] for o in SLOTS.values()]
    print("all three EQ slots identical:", s[0] == s[1] == s[2])
    for name, off, n in BANKS:
        print(f"\n{name}  (flash {SLOTS['active'] + off:#x}, 16 bytes per band: freq, gain dB, Q, type)")
        for i, b in enumerate(bank(d, "active", off, n)):
            t = TYPES[int(b[3])]
            print(f"  {i:2d} {t:10s} {b[0]:7.0f} Hz {b[1]:+5.1f} dB  Q {b[2]:.3g}")
    ok, r = room(d)
    print("\nroom correction valid:", ok)
    for i, v in enumerate(r[:12]):
        print(f"  bin {i:2d} ~{i * FS / 2048:5.0f} Hz  {db(v):+5.1f} dB")
    print("  bins 12+ not equal to 1:", [(i, v) for i, v in enumerate(r) if i >= 12 and abs(v - 1) > 1e-6][:5])
    main_, tw, wf = bank(d, "active", 28, 16), bank(d, "active", 284, 1) + bank(d, "active", 460, 10), bank(d, "active", 300, 1) + bank(d, "active", 620, 10)
    print("\nMain EQ curve, dB (bass/treble at mid):")
    for f in (20, 30, 40, 46, 50, 60, 80, 100, 150, 250, 400, 600, 1000, 1400, 2000, 3100, 5000, 8000, 10000, 12500, 16000):
        lo = chain(main_ + [(150, 5, .7071, 17)], f) / chain(main_, f)
        hi = chain(main_ + [(6000, 3, .7071, 16)], f) / chain(main_, f)
        print(f"  {f:6d} Hz  main {db(chain(main_, f)):+6.1f}   +woofer {db(chain(main_ + wf, f)):+6.1f}   +tweeter {db(chain(main_ + tw, f)):+6.1f}   bass high adds {db(lo):+4.1f}  treble high adds {db(hi):+4.1f}")
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w") as o:
            o.write("hz,main_db,woofer_path_db,tweeter_path_db\n")
            for i in range(201):
                f = 20 * 1000 ** (i / 200)
                o.write(f"{f:.1f},{db(chain(main_, f)):.2f},{db(chain(main_ + wf, f)):.2f},{db(chain(main_ + tw, f)):.2f}\n")
