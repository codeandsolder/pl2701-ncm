# PL2701 NCM hardware benchmark reference

This source builds the RAM image used for the 15,360-byte, 12-datagram, 8 KiB FIFO
tests on a V9b-equipped JUC500. It has an 8-byte interrupt endpoint with a
two-part speed notification. The regular branch carries later development,
full documentation and the hardware results.

Run `make image test sim adapter-sim` with SDCC 4.6.0 #16555 and s51. The
SHA-256 of `build/active.ihx` should be
`17b37a92e9cc67f464f27b3a8e3e5c64237dcc2927e9145293ee0db77c27937e`.

This is a sparse RAM overlay for an existing lab cable. Never flash this file.
The boot ROM and diagnostic firmware are external to this repository. Heavy
unpaced vendor control traffic wedged the MCU during a later profile change.
Use the current branch's guarded host tools, which support `--build` for a
specific pair of IHX and map files. Keep both plugs accessible for recovery.
