#!/usr/bin/env python3
"""Read-only client for the Bestechnic boot ROM (USB be57:0101) in a speaker in update mode.

Only three request types can be sent: SYNC, GET_BOOTMODE and BULK_READ. There is no erase,
write, code-upload or reboot command in this file, and send() refuses anything else.

  besread.py listen                  print what the speaker sends for 5 s; transmits nothing
  besread.py probe                   sync, show boot mode, read the first 64 bytes of flash
  besread.py dump OUT [SIZE [BASE]]  read flash twice, save only if both passes match
                                     (defaults: 4 MiB at 0x2C000000, the best2003 layout)

The port is found automatically (/dev/ttyACM* on Linux, /dev/cu.usbmodem* on macOS);
set BES_PORT to choose one. A backup holds your Bluetooth pairings: keep it private.
"""
import atexit, fcntl, glob, hashlib, os, select, struct, sys, termios, time, tty

FLASH, SIZE, CHUNK = 0x2C000000, 0x400000, 0x4000
SYS, READ, SYNC = 0x00, 0x03, 0x50


class Err(Exception):
    pass


PORT_GLOBS = ("/dev/ttyACM*", "/dev/cu.usbmodem*")   # Linux, macOS


def find_port():
    """The speaker's update-mode serial port, or None. BES_PORT overrides."""
    if os.environ.get("BES_PORT"):
        return os.environ["BES_PORT"]
    for g in PORT_GLOBS:
        hits = sorted(glob.glob(g))
        if hits:
            return hits[0]
    return None


class Port:
    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        excl, nxcl = getattr(termios, "TIOCEXCL", 0x2000740D), getattr(termios, "TIOCNXCL", 0x2000740E)
        fcntl.ioctl(self.fd, excl)          # macOS values above if termios lacks them
        atexit.register(self._release, nxcl)
        tty.setraw(self.fd)
        a = termios.tcgetattr(self.fd)
        a[2] |= termios.CLOCAL | termios.CREAD
        # USB CDC ignores the rate; macOS's termios has no B921600
        a[4] = a[5] = getattr(termios, "B921600", termios.B115200)
        termios.tcsetattr(self.fd, termios.TCSANOW, a)
        self.buf, self.seq = b"", 0

    def _release(self, nxcl):
        try:
            fcntl.ioctl(self.fd, nxcl)
        except OSError:
            pass  # the speaker was already unplugged

    def fill(self, end):
        left = end - time.monotonic()
        if left <= 0 or not select.select([self.fd], [], [], left)[0]:
            return False
        d = os.read(self.fd, 65536)
        if not d:
            raise Err("port closed (speaker disconnected?)")
        self.buf += d
        return True

    def take(self, n, timeout=5):
        end = time.monotonic() + timeout
        while len(self.buf) < n:
            if not self.fill(end):
                raise Err(f"timeout: wanted {n} bytes, have {len(self.buf)}")
        d, self.buf = self.buf[:n], self.buf[n:]
        return d

    def send(self, typ, data):
        ok = (typ == SYNC and data == b"\x01") or (typ == SYS and data == b"\xe3") or (typ == READ and len(data) == 8)
        if not ok:
            raise Err("refused: not a read-only request")
        p = bytes([0xBE, typ, self.seq, len(data)]) + data
        p += bytes([0xFF - (sum(p) & 0xFF)])
        self.seq = (self.seq + 1) & 0xFF
        while p:
            select.select([], [self.fd], [], 5)
            p = p[os.write(self.fd, p):]

    def packet(self, timeout=5):
        end = time.monotonic() + timeout
        while True:
            left = max(0.01, end - time.monotonic())
            if self.take(1, left) != b"\xbe":
                continue
            h = self.take(3, left)
            body = self.take(h[2] + 1, left)
            if (0xBE + sum(h) + sum(body)) & 0xFF == 0xFF:
                return h[0], body[:-1]
            print("  bad checksum, ignored:", (b"\xbe" + h + body).hex(" "))

    def expect(self, typ, timeout=5):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            t, d = self.packet(end - time.monotonic())
            if t == typ:
                return d
            print(f"  other packet type {t:#04x}: {d.hex(' ')}")
        raise Err("timeout waiting for reply")


def sync(p):
    for _ in range(4):
        p.send(SYNC, b"\x01")
        d = p.expect(SYNC, 10)
        names = {0: "boot ROM started", 2: "boot ROM synced", 0x0F: "programmer running", 0x57: "SECURE mode"}
        print(f"SYNC reply {d.hex(' ')}: {names.get(d[0], 'unknown')}")
        if d[0] != 0:
            return d[0]
        time.sleep(0.02)
    raise Err("never left the 'started' state")


def read(p, addr, n):
    p.send(READ, struct.pack("<II", addr, n))
    d = p.expect(READ)
    if d[0] != 0:
        raise Err(f"read at {addr:#x} refused, code {d[0]:#04x}")
    return p.take(n, 10)


def whole(p, base, size, label):
    out, t0 = bytearray(), time.monotonic()
    while len(out) < size:
        out += read(p, base + len(out), min(CHUNK, size - len(out)))
        if len(out) % 0x80000 == 0:
            print(f"  {label}: {len(out) * 100 // size}% {time.monotonic() - t0:.0f}s", flush=True)
    return bytes(out)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("listen", "probe", "dump") or (sys.argv[1] == "dump" and len(sys.argv) < 3):
        sys.exit(__doc__)
    path = find_port()
    if not path:
        sys.exit("no speaker serial port found: the speaker is not in update mode")
    p = Port(path)
    if sys.argv[1] == "listen":
        end = time.monotonic() + 5
        while p.fill(end):
            pass
        print(f"{len(p.buf)} bytes received:", p.buf[:256].hex(" ") or "(nothing)")
        return
    state = sync(p)
    p.send(SYS, b"\xe3")
    try:
        print("boot mode reply:", p.expect(SYS, 2).hex(" "))
    except Err as e:
        print("boot mode:", e)
    if sys.argv[1] == "probe":
        d = read(p, FLASH, 64)
        for i in range(0, 64, 16):
            print(f"{FLASH + i:08x}  {d[i:i + 16].hex(' ')}")
        print("boot magic BE57EC1C at start:", "yes" if d[:4] == bytes.fromhex("1cec57be") else "no")
        return
    size = int(sys.argv[3], 0) if len(sys.argv) > 3 else SIZE
    base = int(sys.argv[4], 0) if len(sys.argv) > 4 else FLASH
    a, b = whole(p, base, size, "pass 1"), whole(p, base, size, "pass 2")
    if a != b:
        sys.exit("the two passes differ; nothing saved")
    with open(sys.argv[2], "xb") as f:
        f.write(a)
    try:
        os.chmod(sys.argv[2], 0o400)
    except OSError:
        pass  # FAT/exFAT drives have no permissions
    print("saved", sys.argv[2], len(a), "bytes, sha256", hashlib.sha256(a).hexdigest())


if __name__ == "__main__":
    try:
        main()
    except (Err, OSError) as e:
        sys.exit(f"error: {e}")
