#!/usr/bin/env python3
"""Guarded flash writer for Bestechnic-based speakers in update mode (USB be57:0101).

  besflash.py list               show the supported speakers and their patches (offline)
  besflash.py check              back up, load the flash helper, re-read all flash; writes nothing
  besflash.py practice           write and erase test patterns in a known-blank area
  besflash.py install PATCH      apply a patch from the speaker's profile (for example: night)
  besflash.py uninstall PATCH    put the original bytes back
  besflash.py restore BACKUP     put the profile's sound-settings sectors back from your own backup

Every run reads all flash through the boot ROM, loads the helper, reads all flash again through
the helper, and stops unless both reads match. That read is saved in backups/ first.

Writes need a profile in profiles/ that matches the speaker's exact firmware build. They are
whole 4 KB sectors that the profile names, need a typed "yes", and are followed by a full
read-back: only the intended sectors may change. Chip erase and the boot-flag write are never
sent. The helper (helpers/<file>) is loaded only if its SHA-256 matches chips.json.
"""
import hashlib, json, os, struct, sys, time, zlib

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import besread, identify  # noqa: E402

num = identify.num
SECTOR, READ_CHUNK = 0x1000, 0x4000
SYS, READ, SYNC, CODE_INFO, CODE, RUN = 0x00, 0x03, 0x50, 0x53, 0x54, 0x55
SECTOR_SIZE, ERASE_BURN_START, ERASE_BURN_DATA, FLASH_CMD = 0x60, 0x61, 0x62, 0x65
ERR_CODE_OK, ERR_BURN_OK = 0x20, 0x60
BACKUPS = os.path.join(HERE, "backups")


class Err(Exception):
    pass


class Link(besread.Port):
    helper = False

    def send(self, typ, data, raw=b""):
        if typ == FLASH_CMD and data[:1] not in (b"\x11", b"\x13"):
            raise Err("refused flash command")  # only GET_ID and GET_SIZE
        if typ not in (SYS, READ, SYNC, CODE_INFO, CODE, RUN, ERASE_BURN_START, ERASE_BURN_DATA, FLASH_CMD):
            raise Err(f"refused message type {typ:#x}")
        if typ == SYS and data != b"\xe3":
            raise Err("refused system command")  # get boot mode only
        p = bytes([0xBE, typ, self.seq, len(data)]) + bytes(data)
        p += bytes([0xFF - (sum(p) & 0xFF)]) + raw
        self.seq = (self.seq + 1) & 0xFF
        while p:
            besread.select.select([], [self.fd], [], 5)
            p = p[os.write(self.fd, p):]

    def expect(self, typ, timeout=10):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            t, d = self.packet(end - time.monotonic())
            if t == typ:
                return d
            if t == SECTOR_SIZE and self.helper:
                continue  # the helper repeats this after a resync
            raise Err(f"unexpected reply type {t:#04x} {d.hex(' ')} while waiting for {typ:#04x}")
        raise Err(f"timeout waiting for reply {typ:#04x}")


class Speaker:
    """One update-mode session: the link, the flash layout and the matched profile."""

    def __init__(self, p, chip, size):
        self.p, self.chip, self.base, self.size = p, chip, num(chip["flash_base"]), size
        self.profile = None

    def read_all(self, label):
        p, out, t0, last = self.p, bytearray(), time.monotonic(), time.monotonic()
        while len(out) < self.size:
            if p.helper and time.monotonic() - last > 10:
                resync_helper(p)
                last = time.monotonic()
            n = min(READ_CHUNK, self.size - len(out))
            p.send(READ, struct.pack("<II", self.base + len(out), n))
            d = p.expect(READ)
            if d[0] != 0:
                raise Err(f"read refused at {len(out):#x}, code {d[0]:#04x}")
            out += p.take(n, 15)
            if len(out) % 0x80000 == 0:
                print(f"  {label}: {len(out) * 100 // self.size}% {time.monotonic() - t0:.0f}s", flush=True)
        return bytes(out)

    def areas(self):
        """Every sector range this profile may ever write, end exclusive."""
        pr, out = self.profile, []
        out.append(tuple(num(x) for x in pr["practice_area"]))
        out += [tuple(num(x) for x in a["range"]) for a in pr.get("restore_areas", {}).values()]
        for patch in pr.get("patches", {}).values():
            out += [(s, s + SECTOR) for s in patch_sectors(patch)]
        return out

    def write_sectors(self, image, offs, area):
        """Erase and write whole 4 KB sectors, one message per sector, waiting for each reply.
        Every sector must lie inside `area` (a list of ranges) and inside the profile's areas."""
        allowed = self.areas()
        for off in offs:
            inside = lambda rs: any(a <= off and off + SECTOR <= b for a, b in rs)  # noqa: E731
            if off % SECTOR or not inside(area) or not inside(allowed):
                raise Err(f"refused: sector {off:#x} is outside the area for this job")
        for off in offs:
            chunk = image[off:off + SECTOR]
            self.p.send(ERASE_BURN_START, struct.pack("<III", self.base + off, SECTOR, SECTOR))
            d = self.p.expect(ERASE_BURN_START)
            if d[:1] != b"\x00":
                raise Err(f"erase start refused at {off:#x}: {d.hex(' ')}")
            self.p.send(ERASE_BURN_DATA, struct.pack("<II", SECTOR, zlib.crc32(chunk)) + b"\0\0\0", chunk)
            d = self.p.expect(ERASE_BURN_DATA, 30)
            if d[:1] != bytes([ERR_BURN_OK]):
                raise Err(f"write failed at {off:#x}: {d.hex(' ')}")
            print(f"  wrote sector {off:#x}")

    def verify(self, before, want, label):
        after = self.read_all(label)
        bad = sorted({i & ~(SECTOR - 1) for i in range(self.size) if after[i] != want[i]})
        changed = sorted({i & ~(SECTOR - 1) for i in range(self.size) if after[i] != before[i]})
        print("  sectors changed:", [hex(x) for x in changed] or "none")
        if bad:
            raise Err(f"read-back does not match in sectors {[hex(x) for x in bad]}")
        return after


def sync_rom(p):
    for _ in range(4):
        p.send(SYNC, b"\x01")
        t, d = p.packet(10)
        if t != SYNC:
            raise Err(f"unexpected reply {t:#x} to sync")
        if d[0] == 0x02:
            return "rom"
        if d[0] == 0x0F:
            p.helper = True
            return "helper"
        if d[0] != 0x00:
            raise Err(f"boot ROM sync code {d[0]:#04x}: secure mode or unknown state, stopping")
        time.sleep(0.02)
    raise Err("could not sync with the boot ROM")


def resync_helper(p):
    p.send(SYNC, b"\x01")
    d = p.expect(SYNC)
    if d[0] != 0x0F:
        raise Err(f"helper resync gave {d[0]:#04x}")


def load_helper(p, chip):
    h = chip["helper"]
    path = os.path.join(HERE, "helpers", h["file"])
    if not os.path.exists(path):
        raise Err(f"helper missing: put {h['file']} in helpers/ (see helpers/README.md)")
    with open(path, "rb") as f:
        blob = f.read()
    if hashlib.sha256(blob).hexdigest() != h["sha256"]:
        raise Err(f"helpers/{h['file']} does not match the checked copy (SHA-256); stopping")
    code, dst = blob[num(h["code_offset"]):-4], struct.unpack("<I", blob[-4:])[0]
    if struct.unpack_from("<I", blob)[0] != num(h["magic"]) or struct.unpack_from("<I", code, 12)[0] != dst:
        raise Err("helper header is not as checked")
    p.send(CODE_INFO, struct.pack("<III", dst, len(code), zlib.crc32(code)))
    d = p.expect(CODE_INFO)
    if d[0] != 0:
        raise Err(f"boot ROM refused the helper, code {d[0]:#04x}")
    p.send(CODE, b"\0\0\0", code)
    d = p.expect(CODE, 30)
    if d[0] != ERR_CODE_OK:
        raise Err(f"helper upload failed, code {d[0]:#04x}")
    p.send(RUN, b"")
    t, d = p.packet(15)
    if t != SECTOR_SIZE:
        raise Err(f"helper did not start: reply {t:#x} {d.hex(' ')}")
    p.helper = True
    print("helper running, version", hex(struct.unpack_from("<H", d)[0]))


def flash_info(sp):
    sp.p.send(FLASH_CMD, b"\x11")
    d = sp.p.expect(FLASH_CMD)
    print("flash ID:", d.hex(" "))
    want_id = sp.profile and sp.profile.get("flash_id")
    if want_id and (d[:1] != b"\0" or d[1:].hex() != want_id):
        raise Err(f"flash ID {d[1:].hex()} is not the profile's {want_id}; stopping")
    sp.p.send(FLASH_CMD, b"\x13")
    d = sp.p.expect(FLASH_CMD)
    print("flash size reply:", d.hex(" "))
    if d[0] != 0 or len(d) < 5:
        raise Err("flash size query failed")
    if struct.unpack_from("<I", d, 1)[0] != sp.size:
        raise Err(f"flash size {struct.unpack_from('<I', d, 1)[0]:#x}, expected {sp.size:#x}; stopping")


def confirm(text):
    print(text)
    if input('Type "yes" to write: ').strip() != "yes":
        raise Err("cancelled; nothing written")


def save(prefix, name, data):
    os.makedirs(BACKUPS, exist_ok=True)
    stem = os.path.join(BACKUPS, time.strftime(f"{prefix}-{name}-%Y%m%d-%H%M%S"))
    for i in range(100):
        path = stem + (f"-{i}" if i else "") + ".bin"
        try:
            with open(path, "xb") as f:
                f.write(data)
            break
        except FileExistsError:
            continue
    else:
        raise Err("could not pick a new backup file name")
    try:
        os.chmod(path, 0o400)
    except OSError:
        pass  # FAT/exFAT flash drives have no permissions
    print("saved", path, "sha256", hashlib.sha256(data).hexdigest()[:16])
    return path


def edits(patch):
    out = []
    for e in patch["edits"]:
        a, o, n = num(e["addr"]), bytes.fromhex(e["old"]), bytes.fromhex(e["new"])
        if len(o) != len(n) or a // SECTOR != (a + len(o) - 1) // SECTOR:
            raise Err(f"bad edit at {a:#x}: sizes differ or it crosses a sector")
        out.append((a, o, n, e["note"]))
    return out


def patch_sectors(patch):
    return sorted({a & ~(SECTOR - 1) for a, *_ in edits(patch)})


def apply_patch(sp, name, install, cur, want):
    patch = sp.profile["patches"].get(name)
    if patch is None:
        raise Err(f"profile {sp.profile['id']} has no patch '{name}'; try: {', '.join(sp.profile['patches'])}")
    es = edits(patch)
    has_old = all(cur[a:a + len(o)] == o for a, o, n, _ in es)
    has_new = all(cur[a:a + len(n)] == n for a, o, n, _ in es)
    if install and has_new or not install and has_old:
        print(f"nothing to do: '{name}' is already", "installed" if install else "removed")
        return
    if not (has_old or has_new):
        raise Err(f"the areas '{name}' changes match neither the original nor the patched bytes; stopping")
    for a, o, n, _ in es:
        want[a:a + len(o)] = n if install else o
    order = [num(s) for s in patch.get("write_order", [])] or patch_sectors(patch)
    if sorted(order) != patch_sectors(patch):
        raise Err("profile write_order does not list exactly the patched sectors")
    if not install:
        order.reverse()
    offs = [s for s in order if want[s:s + SECTOR] != cur[s:s + SECTOR]]
    for a, o, n, note in es:
        print(f"  {a:#08x}  {note}")
    confirm(("Will INSTALL" if install else "Will REMOVE") + f" '{name}' in sectors {[hex(s) for s in offs]}.\n"
            "Keep wall power connected; do not unplug USB until it says done.")
    sp.write_sectors(want, offs, [(s, s + SECTOR) for s in order])
    after = sp.verify(cur, want, "read-back")
    save(sp.profile["id"], "after", after)
    print("done.", patch["summary"] if install else f"'{name}' is removed.",
          "Unplug wall power and USB to leave update mode.")


def practice(sp, cur):
    lo, hi = (num(x) for x in sp.profile["practice_area"])
    if cur[lo:hi] != b"\xff" * (hi - lo):
        raise Err("practice area is not blank; stopping")
    confirm(f"Will write test patterns to blank sectors {lo:#x}-{hi - 1:#x}, then erase them again.")
    want, offs = bytearray(cur), list(range(lo, hi, SECTOR))
    for i, off in enumerate(offs):
        want[off:off + SECTOR] = bytes([0x5A ^ i]) * SECTOR
    sp.write_sectors(want, offs, [(lo, hi)])
    mid = offs[len(offs) // 2]
    want[mid:mid + SECTOR] = bytes(range(256)) * (SECTOR // 256)
    sp.write_sectors(want, [mid], [(lo, hi)])
    sp.verify(cur, want, "practice read-back")
    want[lo:hi] = b"\xff" * (hi - lo)
    sp.write_sectors(want, offs, [(lo, hi)])
    sp.verify(cur, cur, "final read-back")
    print("practice passed: flash is back exactly as it was.")


def restore(sp, cur, backup):
    if identify.match_profile(backup, [sp.profile]) is None:
        raise Err("the backup is not from this firmware build; stopping")
    want = bytearray(cur)
    ranges = [tuple(num(x) for x in a["range"]) for a in sp.profile.get("restore_areas", {}).values()]
    if not ranges:
        raise Err("this profile has no restore areas")
    for lo, hi in ranges:
        want[lo:hi] = backup[lo:hi]
    differ = [o for o in range(0, sp.size, SECTOR) if cur[o:o + SECTOR] != backup[o:o + SECTOR]]
    offs = [o for o in differ if any(lo <= o < hi for lo, hi in ranges)]
    other = [o for o in differ if o not in offs]
    if other:
        print("these sectors also differ from the backup but are left alone (patches, pairings, logs):")
        print("  ", [hex(o) for o in other])
    if not offs:
        print("the sound settings already match the backup; nothing to write")
        return
    confirm(f"Will put sectors {[hex(o) for o in offs]} back from the backup (sound settings only).")
    sp.write_sectors(want, offs, ranges)
    after = sp.verify(cur, want, "read-back")
    save(sp.profile["id"], "after", after)
    print("done. Unplug wall power and USB to leave update mode.")


def list_profiles():
    for pr in identify.load_profiles():
        print(f"{pr['id']}: {pr['model']}, build {pr['build']['REV_INFO']} ({pr['build']['BUILD_DATE']})")
        print(f"  {pr['status']}")
        for name, patch in pr["patches"].items():
            print(f"  patch '{name}': {patch['summary']}")


def main():
    a = sys.argv[1:]
    jobs = {"list": 1, "check": 1, "practice": 1, "install": 2, "uninstall": 2, "restore": 2}
    if not a or a[0] not in jobs or len(a) != jobs[a[0]]:
        sys.exit(__doc__)
    if a[0] == "list":
        return list_profiles()
    backup = None
    if a[0] == "restore":
        with open(a[1], "rb") as f:
            backup = f.read()
    with open(os.path.join(HERE, "chips.json")) as f:
        chips = json.load(f)
    path = besread.find_port()
    if not path:
        raise Err("no speaker serial port found: the speaker is not in update mode")
    p = Link(path)
    if sync_rom(p) == "helper":
        raise Err("the helper is already running; unplug wall power and USB, re-enter update mode, run again")
    chip = chips["best2003"]   # the only chip with a checked helper so far
    sp = Speaker(p, chip, num(chip["default_flash_size"]))
    first = sp.read_all("boot ROM read")
    _, info = identify.build_info(first)
    sp.profile = identify.match_profile(first)
    prefix = sp.profile["id"] if sp.profile else "unknown"
    save(prefix, "before", first)
    if info.get("CHIP") not in chips:
        raise Err(f"firmware says CHIP={info.get('CHIP')}; no checked helper for it. "
                  "The backup above is still useful: see docs/adding-a-speaker.md")
    if info.get("FLASH_SIZE") and num(info["FLASH_SIZE"]) != sp.size:
        raise Err(f"firmware says FLASH_SIZE={info['FLASH_SIZE']}, this tool reads {sp.size:#x}; stopping")
    if sp.profile is None and a[0] != "check":
        raise Err("no profile matches this firmware build, so nothing will be written. "
                  "Run identify.py on the backup and see docs/adding-a-speaker.md")
    print("speaker:", f"{sp.profile['model']} ({sp.profile['id']})" if sp.profile else "unknown build")
    load_helper(p, chip)
    flash_info(sp)
    second = sp.read_all("helper read")
    if first != second:
        raise Err("the two full reads differ; stopping before any write")
    if a[0] == "check":
        print("check passed: the helper runs and both reads match. Nothing was written.")
    elif a[0] == "practice":
        practice(sp, second)
    elif a[0] in ("install", "uninstall"):
        apply_patch(sp, a[1], a[0] == "install", second, bytearray(second))
    elif a[0] == "restore":
        restore(sp, second, backup)


if __name__ == "__main__":
    try:
        main()
    except (Err, besread.Err, OSError) as e:
        sys.exit(f"error: {e}")
