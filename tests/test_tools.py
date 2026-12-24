"""End-to-end tests against the simulated speaker. Run: python3 -m unittest discover -s tests -v

Each test copies the tools into a temporary folder with a fake helper (and a chips.json that
pins the fake helper's hash), starts a simulated speaker on a pseudo-terminal, and runs
besflash.py as a separate process, exactly as a user would.
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import sim_speaker  # noqa: E402
import identify  # noqa: E402

def write(path, data, mode="wb"):
    with open(path, mode) as f:
        f.write(data)


def read(path, mode="rb"):
    with open(path, mode) as f:
        return f.read()


PROFILE = json.loads(read(os.path.join(ROOT, "profiles", "onyx-studio-8-d8c5c2a.json"), "r"))
num = identify.num
NIGHT = PROFILE["patches"]["night"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        for f in ("besflash.py", "besread.py", "identify.py"):
            shutil.copy(os.path.join(ROOT, f), self.tmp)
        shutil.copytree(os.path.join(ROOT, "profiles"), os.path.join(self.tmp, "profiles"))
        os.mkdir(os.path.join(self.tmp, "helpers"))
        helper = sim_speaker.fake_helper()
        with open(os.path.join(self.tmp, "helpers", "programmer2003.bin"), "wb") as f:
            f.write(helper)
        chips = json.loads(read(os.path.join(ROOT, "chips.json"), "r"))
        chips["best2003"]["helper"]["sha256"] = hashlib.sha256(helper).hexdigest()
        write(os.path.join(self.tmp, "chips.json"), json.dumps(chips), "w")
        self.sims = []

    def tearDown(self):
        for s in self.sims:
            s.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def speaker(self, image=None, **kw):
        s = sim_speaker.SimSpeaker(image if image is not None else sim_speaker.synthetic_image(PROFILE), **kw)
        s.start()
        self.sims.append(s)
        return s

    def run_tool(self, sim, *args, answer="yes"):
        env = dict(os.environ, BES_PORT=sim.path)
        r = subprocess.run([sys.executable, "-I", os.path.join(self.tmp, "besflash.py"), *args],
                           input=answer + "\n", capture_output=True, text=True, env=env, timeout=300)
        return r.returncode, r.stdout + r.stderr

    def backups(self):
        d = os.path.join(self.tmp, "backups")
        return sorted(os.listdir(d)) if os.path.isdir(d) else []


class Offline(unittest.TestCase):
    def test_identify_matches_synthetic_image(self):
        img = bytes(sim_speaker.synthetic_image(PROFILE))
        self.assertEqual(identify.match_profile(img, [PROFILE])["id"], PROFILE["id"])
        other = bytes(sim_speaker.synthetic_image(PROFILE, rev="0000000:other"))
        self.assertIsNone(identify.match_profile(other, [PROFILE]))
        self.assertIsNone(identify.match_profile(img[:-0x1000], [PROFILE]))

    def test_night_code_matches_its_source(self):
        import build_night
        es = {num(e["addr"]): e for e in NIGHT["edits"]}
        self.assertEqual(es[build_night.CAVE]["new"], build_night.cave_code().hex())
        stub = build_night.bl(build_night.CODE_BASE + build_night.STUB,
                              build_night.CODE_BASE + build_night.CAVE, link=False)
        self.assertEqual(es[build_night.STUB]["new"], stub.hex())
        self.assertEqual(sorted(num(s) for s in NIGHT["write_order"]),
                         sorted({a & ~0xFFF for a in es}))

    def test_link_refuses_dangerous_commands(self):
        import besflash
        sim = sim_speaker.SimSpeaker(bytes(16))
        try:
            p = besflash.Link(sim.path)
            for typ, data in ((0x65, b"\x12"), (0x65, b"\x21"), (0x00, b"\xf1"), (0x63, b""), (0x66, b"")):
                with self.assertRaises(besflash.Err):
                    p.send(typ, data)
        finally:
            sim.close()

    def test_besread_is_read_only(self):
        import besread
        sim = sim_speaker.SimSpeaker(bytes(16))
        try:
            p = besread.Port(sim.path)
            for typ, data in ((0x61, bytes(12)), (0x53, bytes(12)), (0x55, b""), (0x03, bytes(4)), (0x00, b"\xf1")):
                with self.assertRaises(besread.Err):
                    p.send(typ, data)
        finally:
            sim.close()


class OnSimulator(Base):
    def test_besread_dump_matches_flash(self):
        sim = self.speaker()
        out = os.path.join(self.tmp, "dump.bin")
        r = subprocess.run([sys.executable, "-I", os.path.join(self.tmp, "besread.py"), "dump", out],
                           capture_output=True, text=True, env=dict(os.environ, BES_PORT=sim.path), timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(read(out), bytes(sim.img))
        self.assertEqual(sim.written, [])

    def test_check_writes_nothing_and_saves_backup(self):
        sim = self.speaker()
        before = bytes(sim.img)
        rc, out = self.run_tool(sim, "check")
        self.assertEqual(rc, 0, out)
        self.assertIn("check passed", out)
        self.assertEqual(sim.written, [])
        self.assertEqual(bytes(sim.img), before)
        self.assertEqual(len(self.backups()), 1)

    def test_practice_leaves_flash_unchanged(self):
        sim = self.speaker()
        before = bytes(sim.img)
        rc, out = self.run_tool(sim, "practice")
        self.assertEqual(rc, 0, out)
        lo, hi = (num(x) for x in PROFILE["practice_area"])
        self.assertTrue(all(lo <= o < hi for o in sim.written))
        self.assertEqual(bytes(sim.img), before)

    def test_install_then_uninstall_night(self):
        sim = self.speaker()
        stock = bytes(sim.img)
        rc, out = self.run_tool(sim, "install", "night")
        self.assertEqual(rc, 0, out)
        self.assertEqual(sim.written, [num(s) for s in NIGHT["write_order"]])
        for e in NIGHT["edits"]:
            a, new = num(e["addr"]), bytes.fromhex(e["new"])
            self.assertEqual(bytes(sim.img[a:a + len(new)]), new)
        changed = {o for o in range(0, len(stock), 0x1000) if stock[o:o + 0x1000] != sim.img[o:o + 0x1000]}
        self.assertEqual(changed, {num(s) for s in NIGHT["write_order"]})
        rc, out = self.run_tool(self.speaker(sim.img), "install", "night")
        self.assertIn("already installed", out)
        sim2 = self.speaker(sim.img)
        rc, out = self.run_tool(sim2, "uninstall", "night")
        self.assertEqual(rc, 0, out)
        self.assertEqual(sim2.written, list(reversed([num(s) for s in NIGHT["write_order"]])))
        self.assertEqual(bytes(sim2.img), stock)

    def test_answer_no_writes_nothing(self):
        sim = self.speaker()
        rc, out = self.run_tool(sim, "install", "night", answer="no")
        self.assertNotEqual(rc, 0)
        self.assertIn("cancelled", out)
        self.assertEqual(sim.written, [])

    def test_unknown_build_refuses_writes(self):
        sim = self.speaker(sim_speaker.synthetic_image(PROFILE, rev="1234567:best2600w_mbox"))
        rc, out = self.run_tool(sim, "install", "night")
        self.assertNotEqual(rc, 0)
        self.assertIn("no profile matches", out)
        self.assertFalse(sim.helper)
        self.assertEqual(sim.written, [])
        self.assertTrue(self.backups()[0].startswith("unknown-before-"))
        rc, out = self.run_tool(self.speaker(sim.img), "check")
        self.assertEqual(rc, 0, out)

    def test_half_installed_is_refused(self):
        img = sim_speaker.synthetic_image(PROFILE)
        e = NIGHT["edits"][0]
        a, new = num(e["addr"]), bytes.fromhex(e["new"])
        img[a:a + len(new)] = new
        sim = self.speaker(img)
        rc, out = self.run_tool(sim, "install", "night")
        self.assertNotEqual(rc, 0)
        self.assertIn("match neither", out)
        self.assertEqual(sim.written, [])

    def test_faulty_writes_are_caught(self):
        for fault in ("neighbour", "drop"):
            sim = self.speaker(faults={fault})
            rc, out = self.run_tool(sim, "install", "night")
            self.assertNotEqual(rc, 0, fault)
            self.assertIn("read-back does not match", out, fault)

    def test_wrong_helper_is_not_loaded(self):
        with open(os.path.join(self.tmp, "helpers", "programmer2003.bin"), "ab") as f:
            f.write(b"\0")
        sim = self.speaker()
        rc, out = self.run_tool(sim, "check")
        self.assertNotEqual(rc, 0)
        self.assertIn("does not match the checked copy", out)
        self.assertFalse(sim.helper)

    def test_missing_helper_explains(self):
        os.remove(os.path.join(self.tmp, "helpers", "programmer2003.bin"))
        rc, out = self.run_tool(self.speaker(), "check")
        self.assertIn("helper missing", out)

    def test_wrong_flash_id_is_refused(self):
        sim = self.speaker(flash_id=b"\xc8\x40\x16")
        rc, out = self.run_tool(sim, "install", "night")
        self.assertNotEqual(rc, 0)
        self.assertIn("flash ID", out)
        self.assertEqual(sim.written, [])

    def test_restore_only_touches_sound_settings(self):
        backup = bytes(sim_speaker.synthetic_image(PROFILE))
        img = bytearray(backup)
        img[0x3F3000:0x3F3010] = b"\0" * 16      # self-tuning changed the room table
        img[0x3FC000:0x3FC010] = b"\0" * 16      # pairing data changed
        path = os.path.join(self.tmp, "mine.bin")
        write(path, backup)
        sim = self.speaker(img)
        rc, out = self.run_tool(sim, "restore", path)
        self.assertEqual(rc, 0, out)
        self.assertEqual(sim.written, [0x3F3000])
        self.assertEqual(bytes(sim.img[0x3F3000:0x3F4000]), backup[0x3F3000:0x3F4000])
        self.assertEqual(bytes(sim.img[0x3FC000:0x3FC010]), b"\0" * 16)

    def test_restore_refuses_other_builds_backup(self):
        other = bytes(sim_speaker.synthetic_image(PROFILE, date="Jan  1 2025 00:00:00"))
        path = os.path.join(self.tmp, "other.bin")
        write(path, other)
        sim = self.speaker()
        rc, out = self.run_tool(sim, "restore", path)
        self.assertNotEqual(rc, 0)
        self.assertIn("not from this firmware build", out)
        self.assertEqual(sim.written, [])


if __name__ == "__main__":
    unittest.main()
