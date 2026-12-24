# Adding a speaker or firmware build

Writes are only allowed for builds that have a profile, so new speakers start read-only.

## 1. Find out whether it is a Bestechnic speaker

The Onyx Studio 8 uses a Bestechnic (BES) chip. Other models may use one too, and each has to
be checked. The signs:

- **It shows up over USB.** In update mode, a USB device `be57:0101` "bestechnic CDC DEVICE" appears.
  To check, run `lsusb` on Linux, or `system_profiler SPUSBDataType` on macOS.
- **The update-mode buttons vary by model.** On the Onyx Studio 8, with wall power on, hold
  Volume +, Volume − and Play for 10 s. Service manuals and repair forums often list the
  combination as "DFU" or "firmware upgrade mode". Some speakers expose USB only for charging,
  and those can't be reached this way.
- **The boot ROM answers.** `python3 besread.py probe` syncs and reads the first 64 bytes.
  `boot magic BE57EC1C at start: yes` is a good sign.

## 2. Back it up and identify it

```bash
python3 besread.py dump backup.bin
```

```bash
python3 identify.py backup.bin
```

If the chip isn't best2003, the flash may sit at a different address or have a different size:
`besread.py dump OUT SIZE BASE`. The `FLASH_BASE` and `FLASH_SIZE` lines from `identify.py`
help. The boot ROM reads from an alias of that base. On best2003, `FLASH_BASE=0x28000000` is
read at `0x2C000000`.

The `identify.py` output contains no personal data. To ask for support, open an issue with that
output, the model name and the update-mode buttons. Never attach the backup file: it holds your
pairings, and it is the manufacturer's code.

## 3. Write a profile

Copy `profiles/onyx-studio-8-d8c5c2a.json` and change it:

| Field | Meaning |
|---|---|
| `id` | `<model>-<short REV_INFO hash>` |
| `chip` | key in `chips.json`; a new chip also needs its helper and hash there |
| `flash_id`, `flash_size` | from `besflash.py check` output (`flash ID: 00 xx xx xx`) |
| `build` | `REV_INFO`, `BUILD_DATE` and the range that holds the build block |
| `practice_area` | a blank (all `ff`) range of whole sectors, for `besflash.py practice` |
| `restore_areas` | sectors that `restore` may copy back from a backup |
| `patches.<name>.edits` | `addr`, `old`, `new` and `note` for each change; each edit stays inside one 4 KB sector |
| `patches.<name>.write_order` | every patched sector, with code first and the hook that calls it last |

Then add tests for it. `tests/sim_speaker.synthetic_image(profile)` builds a fake flash image
from any profile, and the Onyx tests in `tests/test_tools.py` show how to use it. Run
`python3 -m unittest discover -s tests`.

## 4. Rules for patches

- **Use what's there or blank space.** Change existing settings, or add code in flash that reads as blank
  (`ff`) and that nothing loads. Check that the area isn't copied into RAM at boot and isn't a
  data or settings partition.
- **Keep start-up safe.** If start-up crashes, the speaker may not be recoverable. Hook only
  code that runs on a user action, such as a button handler, never anything on the boot path.
- **Write down how you know.** Each patch says why its address is right: the function, the
  call that reaches it, and the disassembly you checked.
- **Test on the simulator first,** then `check` and `practice` on the real speaker, and only
  then the patch.
