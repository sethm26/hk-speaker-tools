# Flash helper

To write flash, `besflash.py` uploads a small Bestechnic "programmer" into the speaker's RAM. The
boot ROM alone can only read. The helper is not in this repository because it is copyright
Bestechnic, and no licence to redistribute it has been found. The repository that hosts the copy
below says: "This file is obviously copyright BES."

## best2003 (Onyx Studio 8)

1. Download `programmer2003.bin` yourself from
   <https://github.com/fantomgs/bestool-py/blob/master/payload/programmer2003.bin>.
2. Put it in this folder as `helpers/programmer2003.bin`.
3. Check it:

   ```bash
   sha256sum helpers/programmer2003.bin
   ```

   On macOS, use `shasum -a 256 helpers/programmer2003.bin` instead.

   It must print
   `55f4a2d14a0afe30c9d368fc4fb8a19a4381acfa8c45911794424b5ec3b34b31`. If it doesn't,
   `besflash.py` refuses to use it.

What is known about this file (from static analysis, not from source code):

- 64,760 bytes, built Nov 19 2021, for the best2003 memory map.
- It loads at `0x20010844`, and the boot ROM accepts it on the Onyx Studio 8 (no secure boot).
- It reports version 0x103.
- It writes only when asked to.
- Its own partition checks are for a 16 MB layout, so they do not protect a 4 MB speaker's
  factory data. That is why `besflash.py` enforces its own sector list.

The official Bestechnic download host (`downloads.openharmony.cn`) no longer resolves.
