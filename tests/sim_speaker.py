"""A simulated speaker in update mode: the boot ROM and flash helper protocol over a pseudo-terminal.

Used by test_tools.py. It never touches real hardware. The flash image is synthetic: random
bytes with the build block and the original patch bytes a profile expects, no vendor code.
"""
import os, random, struct, threading, tty, zlib

SYNC, READ, SYS, CODE_INFO, CODE, RUN = 0x50, 0x03, 0x00, 0x53, 0x54, 0x55
SECTOR_SIZE, ERASE_BURN_START, ERASE_BURN_DATA, FLASH_CMD = 0x60, 0x61, 0x62, 0x65
SECTOR = 0x1000


def num(x):
    return int(x, 0) if isinstance(x, str) else x


def fake_helper(dst=0x20010844, size=0x400):
    """A file shaped like the real helper: magic, code at 0x61C whose word 3 is the load address."""
    code = bytearray(random.Random(1).randbytes(size))
    struct.pack_into("<I", code, 12, dst)
    return struct.pack("<I", 0xBE57EC1C) + bytes(0x61C - 4) + bytes(code) + struct.pack("<I", dst)


def synthetic_image(profile, rev=None, date=None):
    size = num(profile["flash_size"])
    img = bytearray(random.Random(2).randbytes(size))
    img[:4] = bytes.fromhex("1cec57be")
    lo, hi = (num(x) for x in profile["practice_area"])
    img[lo:hi] = b"\xff" * (hi - lo)
    b = profile["build"]
    block = (f"\0\nCHIP={profile['chip']}\nKERNEL=LITEOS_M\nFLASH_SIZE={size:#x}\n"
             f"BUILD_DATE={date or b['BUILD_DATE']}\nREV_INFO={rev or b['REV_INFO']}\n\0").encode()
    at = num(b["search"][0]) + 0x2BE
    img[at:at + len(block)] = block
    for patch in profile["patches"].values():
        for e in patch["edits"]:
            a, old = num(e["addr"]), bytes.fromhex(e["old"])
            img[a:a + len(old)] = old
    return img


class SimSpeaker(threading.Thread):
    """faults: 'neighbour' erases the next sector too; 'drop' acks a write without doing it."""

    def __init__(self, image, base=0x2C000000, flash_id=b"\x85\x60\x16", faults=()):
        super().__init__(daemon=True)
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        self.path = os.ttyname(self.slave)
        self.img, self.base, self.flash_id, self.faults = bytearray(image), base, flash_id, set(faults)
        self.helper, self.code_len, self.burn, self.written, self.syncs = False, 0, None, [], 0
        self.buf = b""

    def take(self, n):
        while len(self.buf) < n:
            try:
                d = os.read(self.master, 65536)
            except OSError:
                raise EOFError
            if not d:
                raise EOFError
            self.buf += d
        d, self.buf = self.buf[:n], self.buf[n:]
        return d

    def reply(self, typ, seq, data):
        p = bytes([0xBE, typ, seq, len(data)]) + bytes(data)
        os.write(self.master, p + bytes([0xFF - (sum(p) & 0xFF)]))

    def run(self):
        try:
            while True:
                self.handle()
        except EOFError:
            pass

    def handle(self):
        if self.take(1) != b"\xbe":
            return
        typ, seq, n = self.take(3)
        data = self.take(n)
        self.take(1)  # checksum (the tools compute it; trust it here)
        if typ == SYNC:
            self.syncs += 1
            self.reply(SYNC, seq, [0x0F if self.helper else (0x00 if self.syncs == 1 else 0x02)])
        elif typ == SYS:
            self.reply(SYS, seq, b"\x00\x80\x04\x00\x00")
        elif typ == READ:
            addr, ln = struct.unpack("<II", data)
            off = addr - self.base
            self.reply(READ, seq, [0])
            os.write(self.master, bytes(self.img[off:off + ln]))
        elif typ == CODE_INFO:
            _, self.code_len, self.code_crc = struct.unpack("<III", data)
            self.reply(CODE_INFO, seq, [0])
        elif typ == CODE:
            code = self.take(self.code_len)
            self.reply(CODE, seq, [0x20 if zlib.crc32(code) == self.code_crc else 0x21])
        elif typ == RUN:
            self.helper = True
            self.reply(SECTOR_SIZE, seq, b"\x03\x01")
        elif typ == FLASH_CMD and data[:1] == b"\x11":
            self.reply(FLASH_CMD, seq, b"\0" + self.flash_id)
        elif typ == FLASH_CMD and data[:1] == b"\x13":
            self.reply(FLASH_CMD, seq, b"\0" + struct.pack("<I", len(self.img)))
        elif typ == ERASE_BURN_START:
            addr, ln, _ = struct.unpack("<III", data)
            self.burn = addr - self.base
            self.reply(ERASE_BURN_START, seq, [0])
        elif typ == ERASE_BURN_DATA:
            ln, crc = struct.unpack_from("<II", data)
            chunk = self.take(ln)
            off = self.burn
            if zlib.crc32(chunk) != crc:
                return self.reply(ERASE_BURN_DATA, seq, [0x61])
            if "drop" not in self.faults:
                self.img[off:off + ln] = chunk
            if "neighbour" in self.faults:
                self.img[off + ln:off + ln + SECTOR] = b"\xff" * SECTOR
            self.written.append(off)
            self.reply(ERASE_BURN_DATA, seq, [0x60])
        else:
            self.reply(typ, seq, [0xFF])

    def close(self):
        for fd in (self.master, self.slave):
            try:
                os.close(fd)
            except OSError:
                pass
