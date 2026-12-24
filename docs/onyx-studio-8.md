# Onyx Studio 8 notes

These notes are about firmware build `d8c5c2a:best2600w_mbox`, built Oct 11 2024. They come
from reading a backup and the boot ROM. Addresses are flash offsets unless marked RAM.

## Hardware

| Part | Details |
|---|---|
| Chip | Bestechnic BES2600WM (SDK name best2003) |
| Main processor | Cortex-M33; runs code straight from flash at `0x0C000000`, with aliases `0x2C000000`, `0x28000000` and `0x08000000` |
| Sound processor | Cortex-A7 DSP; its program is at `0x16A3C0` and is copied to RAM `0x50000000` at start-up, without a checksum |
| Flash | 4 MB, ID `85 60 16` |
| USB-C | device only (5.1 kΩ pull-downs); no USB host and no file system, so firmware can't be loaded from a flash drive |
| Secure boot | none: the boot ROM runs an unsigned helper |

## Update mode and recovery limits

- **Entering update mode.** With wall power on and the speaker on, hold Volume +, Volume − and
  Play for 10 s. The firmware then sets boot mode `0x480` (force USB download, skip flash boot)
  and restarts into the boot ROM. A `be57:0101` USB serial device appears.
- **Update mode is entered from the firmware.** The boot ROM, built Jun 10 2021, starts USB
  download only when the firmware has asked for it. The fuse for always-on USB download is not
  set.
- **The fallback needs an invalid header.** The fuse enables UART download, but the ROM only
  falls back to it when the flash header is invalid.
- **So:** firmware that starts but crashes before the buttons work cannot be reached over USB.
  Patches must not touch anything on the start-up path.

## Boot ROM protocol (as used here)

Packets are `BE type seq len data… checksum`, with the bytes summing to `0xFF`.

| Type | Name | Use |
|---|---|---|
| `0x50` | SYNC | replies 2 for the ROM, 0x0F once the helper runs |
| `0x00` + `E3` | get boot mode | — |
| `0x03` | read `<addr u32, len u32>` | status, then raw bytes |
| `0x53` / `0x54` / `0x55` | code info / code / run | upload and start the helper |
| `0x60` | sector size | sent by the helper once it starts |
| `0x61` | erase-and-write start `<addr, len, 0x1000>` | helper only |
| `0x62` | erase-and-write data `<len, crc32, seq[3]>` + raw | helper only; `0x60` means OK |
| `0x65` | flash command | `0x11` reads the ID, `0x13` the size; nothing else is sent |

## Sound processing ("HarDSP" on the A7)

The signal path runs at 48 kHz in floating point:

1. room correction
2. source, volume and headroom gain (−19.5 dB)
3. main EQ, 16 bands
4. split: high-pass to the two tweeters, low-pass (L+R)/2 to the woofer
5. limiters
6. tweeter EQ and woofer EQ, 10 bands each
7. driver gains and delay

| What | Flash offset | Notes |
|---|---|---|
| Live settings block | `0x1C21E8` | 880 bytes, copied to RAM `0x50057E28` |
| EQ slot 0 | `0x1C2558` | identical copy of the live block in stock firmware |
| EQ slot 1 | `0x1C28C8` | identical copy; Night changes this one |
| Room-correction table | `0x3F2000` | flag `0x66`, `"0DMH"`, length `0x100C`, XOR checksum, then 1024 float gains in 23.4 Hz steps |

Inside the block, each band is four little-endian floats: frequency, gain in dB, Q and type.
The types are 0 off, 2 high-pass, 6 low-pass, 11 bell, 16 high shelf and 17 low shelf. The banks
sit at these offsets:

| Offset | Bank |
|---|---|
| +28 | main EQ |
| +284 | tweeter crossover |
| +300 | woofer crossover |
| +460 | tweeter EQ |
| +620 | woofer EQ |

`python3 tools/eqmap.py BACKUP.bin` prints them all with a calculated curve. The factory main
EQ boosts 46 Hz by +11.5 dB (Q 2), 3.1 kHz by +4 dB, and 10 kHz and 12.5 kHz by +3 dB. The bass
and treble buttons use bands 14 and 15: a shelf at 150 Hz (±5 dB) and one at 6 kHz (±3 dB).

**EQ mode.** The DSP parameter `0x10010030` (EQ mode), handled at RAM `0x5001E118`, copies slot
0 or slot 1 into the live block and redesigns the filters. Value 2, or the current value, does
nothing. Stock firmware never switches modes, and the main processor never sends the DSP
treble command (`0xF`, parameter `0x10010101`).

**Room correction.** Self-tuning reruns when the speaker moves to wall power or a stereo pair
disconnects, and saves its result at power-off. A custom room table therefore does not last.
That is why Night uses the EQ slots instead.

## The Night patch

| Where | Change |
|---|---|
| Slot 1, main bands 3, 4, 5, 9, 10, 12, 13 | gains cut to 6.0, 2.0, 1.0, 2.0, 1.0, 1.5 and 1.5 dB |
| DSP `0x18C63C` (RAM `0x5002227C`) | `movw r1,#0x101` → `#0x30`, so DSP command `0xF` now sets the EQ mode |
| `0xC9250` | the empty Bluetooth + Volume + click handler (`bx lr`) branches to `0x0C3E8000` |
| `0x3E8000` | 56 bytes of Thumb-2 code in blank flash |

The new code at `0x3E8000` runs these steps:

1. It flips a spare RAM byte at `0x340B43E1`.
2. It sends `{type 0xF, value 0 or 1}` with the main-to-DSP command sender at `0x33B64`.
3. It calls the light-pattern function `app_status_indication_set` at `0xC848C`, with 0x38 or
   0x39, the self-tuning on and off patterns.

The source is in `tools/build_night.py`. Every branch target and the literal were checked by
disassembly. The mode resets to stock at power-on, because the DSP program reloads the stock live block.

Free slots seen but not used: the Bluetooth + Volume − click handler at `0xC91F8` is also empty.
