# hk-speaker-tools

Back up, inspect and carefully patch the firmware of Harman Kardon speakers built on Bestechnic
chips, over USB-C, from Linux or macOS. Python 3 only, no other packages.

> [!WARNING]
> Writing firmware can leave a speaker unusable, and this is not a Harman tool. On the Onyx
> Studio 8, a speaker whose firmware crashes at start-up cannot be recovered over USB (see
> [docs/onyx-studio-8.md](docs/onyx-studio-8.md#recovery-limits)). The writer is built to refuse
> anything it has not been told is safe. Even so, you use it at your own risk, and it may void
> your warranty.

## Supported speakers

| Speaker | Firmware build | Backup | Patches |
|---|---|---|---|
| Onyx Studio 8 | `d8c5c2a:best2600w_mbox`, built Oct 11 2024 | yes | `night`: a Night sound preset on Bluetooth + Volume + |
| Other Harman Kardon speakers with a Bestechnic chip | any | probably: try `besread.py probe` | none until someone adds a profile |

Testing so far: on one Onyx Studio 8, backup, `check`, `practice` and `install night` all worked
with the first version of this writer. `uninstall night`, and this version of the writer, have
been tested on the simulator only.

A patch is pinned to one exact firmware build. If your speaker runs a different build, the
writer refuses to write and tells you so. [docs/adding-a-speaker.md](docs/adding-a-speaker.md)
explains how to add a speaker or a build.

## What's here

| File | What it does | Writes to the speaker? |
|---|---|---|
| `besread.py` | Talks to the boot ROM: probe, full backup | Never: it can only send sync, boot-mode and read requests |
| `identify.py` | Reads a backup file and names its chip, build and profile | No, it reads a file |
| `besflash.py` | Backs up, checks, then applies or removes a profile's patches | Only sectors that the profile names, and only after you type `yes` |
| `profiles/*.json` | One per speaker build: patch bytes, allowed areas, update-mode steps | — |
| `chips.json` | Flash layout and the pinned flash-helper hash for each chip | — |
| `tools/eqmap.py` | Decodes the Onyx Studio 8 factory EQ from a backup | No |
| `tools/build_night.py` | Source of the Night patch; rebuilds its bytes from your backup | No |
| `tests/` | A simulated speaker and end-to-end tests | No |

## Quick start (Onyx Studio 8)

1. **Put the speaker in update mode.** Connect wall power and turn the speaker on. Plug USB-C
   into the computer, using a port on the computer itself rather than a hub. Hold **Volume +,
   Volume − and Play** for about 10 seconds, until the light goes off. A serial port appears:
   `/dev/ttyACM0` on Linux, `/dev/cu.usbmodem…` on macOS.

   On Linux you may need permission to open the port. Add yourself to the `dialout` group, or
   install this udev rule and replug the speaker:

   ```bash
   echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="be57", ATTRS{idProduct}=="0101", MODE="0660", TAG+="uaccess"' | sudo tee /etc/udev/rules.d/70-bestechnic.rules
   ```

2. **Back it up.** This never writes anything:

   ```bash
   python3 besread.py dump my-speaker-backup.bin
   ```

   ```bash
   python3 identify.py my-speaker-backup.bin
   ```

   Keep the backup private. It contains your Bluetooth pairings and the speaker's
   factory data.

3. **Get the flash helper.** Writing needs a small program that runs in the speaker's RAM. It is
   copyright Bestechnic and is not included here: see [helpers/README.md](helpers/README.md).

4. **Check, then practise.** `check` loads the helper and confirms that two full reads match.
   `practice` writes test patterns to blank flash and erases them again. Neither changes how the
   speaker works.

   ```bash
   python3 besflash.py check
   ```

   ```bash
   python3 besflash.py practice
   ```

5. **Install Night.**

   ```bash
   python3 besflash.py install night
   ```

   Unplug wall power and USB to leave update mode. After that, press **Bluetooth + Volume +** to
   switch between the stock sound and Night. The light flashes the self-tuning pattern each time,
   and the speaker starts in stock after every power-on.

   To remove it, run this in update mode:

   ```bash
   python3 besflash.py uninstall night
   ```

   Removal puts back the original bytes stored in the profile, so it needs no backup.

Each `besflash.py` run saves a full backup in `backups/` before doing anything else, and another
after any write. `python3 besflash.py restore BACKUP.bin` puts the sound-settings sectors (room
correction and self-tuning data) back from one of your own backups. It leaves pairings alone.

## How the writer stays safe

- **No unknown builds.** It refuses to write unless the backup it just took matches a profile's
  exact build: the `REV_INFO` and `BUILD_DATE` strings, flash size and flash chip ID.
- **Only listed bytes.** Patches are lists of `old → new` bytes. It writes only when every
  `old` (to install) or every `new` (to remove) is present. A half-changed or modified speaker
  is refused.
- **Only listed sectors.** It writes whole 4 KB sectors that the profile lists and nothing
  else. Chip erase and the boot-flag write are never sent.
- **Two reads first.** Before any write, it reads all flash through the boot ROM and again
  through the helper, and both reads must match.
- **Full read-back after.** After writing, it reads all flash again, and only the intended
  sectors may differ.
- **Hooks go in last.** Code is written before the hook that calls it, and removed in the
  reverse order.
- **Pinned helper.** The helper is used only if its SHA-256 matches `chips.json`.

Run the tests with `python3 -m unittest discover -s tests -v`. They cover the refusals above,
using a simulated speaker and a synthetic flash image with no vendor code.

## Not affiliated

Harman Kardon and Onyx Studio are trademarks of Harman International. This project is not made,
endorsed or supported by Harman or Bestechnic. It contains no firmware from either company: only
the few original bytes each patch replaces, so that it can check them and put them back.

## Licence

MIT, see [LICENSE](LICENSE). The flash helper is not covered: it is Bestechnic's and is not in
this repository.
