#!/usr/bin/env python3
"""Identify a flash backup: chip, firmware build and matching profile. Reads a file only.

  identify.py BACKUP.bin

Prints the firmware's build-information block (CHIP=, BUILD_DATE=, REV_INFO= and so on) and the
profile in profiles/ that matches it, if any. The output contains no pairing or user data, so it
is safe to paste into an issue when asking for a new speaker to be supported.
"""
import glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
LINE = re.compile(rb"^[A-Z][A-Z0-9_]*=[ -~]*$")


def num(x):
    return int(x, 0) if isinstance(x, str) else x


def build_info(image):
    """The KEY=value build block the Bestechnic SDK links into the image, as (offset, dict)."""
    i = image.find(b"\nCHIP=")
    if i < 0:
        return None, {}
    lo = max(0, i - 0x400)
    start = image.rfind(b"\0", lo, i) + 1 or lo
    end = image.find(b"\0", i)
    info = {}
    for ln in image[start:end].split(b"\n"):
        if LINE.match(ln):
            k, v = ln.decode().split("=", 1)
            info.setdefault(k, v)
    return start, info


def load_profiles():
    out = []
    for path in sorted(glob.glob(os.path.join(HERE, "profiles", "*.json"))):
        with open(path) as f:
            out.append(json.load(f))
    return out


def match_profile(image, profiles=None):
    """The profile whose exact build this image is, or None."""
    _, info = build_info(image)
    for p in profiles if profiles is not None else load_profiles():
        b = p["build"]
        lo, hi = (num(x) for x in b["search"])
        tag = ("REV_INFO=" + b["REV_INFO"] + "\n").encode()
        if len(image) == num(p["flash_size"]) and tag in image[lo:hi] \
                and info.get("REV_INFO") == b["REV_INFO"] and info.get("BUILD_DATE") == b["BUILD_DATE"]:
            return p
    return None


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    with open(sys.argv[1], "rb") as f:
        image = f.read()
    print(f"size: {len(image):#x} bytes")
    print("boot header BE57EC1C at start:", "yes" if image[:4] == bytes.fromhex("1cec57be") else "no")
    off, info = build_info(image)
    if not info:
        print("no build-information block found (not a Bestechnic SDK image, or a different layout)")
    else:
        print(f"build information at {off:#x}:")
        for k, v in info.items():
            print(f"  {k}={v}")
    p = match_profile(image)
    if p:
        print(f"matching profile: {p['id']} ({p['model']})")
        for name, patch in p["patches"].items():
            print(f"  patch '{name}': {patch['summary']}")
    else:
        print("matching profile: none. Writes are refused for this build; see docs/adding-a-speaker.md")


if __name__ == "__main__":
    main()
