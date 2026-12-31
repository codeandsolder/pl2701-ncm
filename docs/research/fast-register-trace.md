# Raw packet-engine timing, 2026-12-05

## Method
Read-only V9b live overlays, unchanged descriptor hook; no NOR writes. Fast six-read, single-read calibration, and spaced six-read variants each passed 2,040 mocked selector/bank/latch cases. Fast and spaced each collected 101,376 actual register reads; single calibration collected 16,896. Effective timer calibration 4.979793 MHz. Dominant low-count decrement is 76 bytes in 150–151 ns or 92 bytes in 183–185 ns, consistent with approximately 500 MB/s decoded active packet serialization. High count descends 04→03→02→01→00→04; do not interpret partial high count as partially filled incoming FIFO. This is register observation, not direct wire decoding.

## Event capture
V6 and V7 track entry/exit of exact high-count states 04 and 03, respectively. Two selectors (FC87 and FE87); up to 96 four-byte events per capture, timer and surrounding states, bounded idle/full timeouts. Each passed 2,080 mocked tests. Across seven campaigns: 2,464 captures, 10,280 mocked cases, verified 56 GiB payload (2 GiB each unidirectional and 2 GiB in each duplex direction per campaign). State04 can be missed when fleeting; state03 yields packet periods agreeing with host rate to within 1% in all active directions below. One stock duplex FC capture rejected due ambiguous modulo timestamp gaps.

| Configuration | Direction/load | Mean period (us) | Measured Gbit/s | Trace-derived Gbit/s |
|---|---|---:|---:|---:|
| Stock | FC forward only | 3.4086 | 2.398 | 2.403 |
| Stock | FE reverse only | 3.3862 | 2.421 | 2.419 |
| Stock | FC duplex | 3.5666 | 2.299 | 2.297 |
| Stock | FE duplex | 3.4826 | 2.370 | 2.352 |
| Hub IN burst8 | FC forward only | 3.0532 | 2.694 | 2.683 |
| Hub IN burst8 | FE reverse only | 3.4083 | 2.422 | 2.404 |
| Hub IN burst8 | FC duplex | 3.1250 | 2.607 | 2.621 |
| Hub IN burst8 | FE duplex | 4.0156 | 2.031 | 2.040 |

Stock FC state04 duration median/mean/p95 1.2049/1.3104/1.4057 us, duplex median 1.4057 us. Burst8 detected state04 median 0.4016 us, but substantial missed events (only 11/44 full forward captures; inferred 1.059 vs measured 2.695 Gbit/s), so this is not an unbiased gap estimate. Use state03 instead. Stock FC has zero intervals <=12 ticks (~2.41 us); burst8 FC has 733/4174 (17.56%) forward and 1129/4172 (27.06%) duplex, clustered up to seven consecutive short intervals. FE duplex intervals >=25 ticks (~5.02 us) rise from 13.82% to 29.40%. Burst8 improves forward unidirectional ~12%, but redistributes duplex capacity: aggregate 4.668 stock vs 4.638 burst8 in state03 campaigns. Strong evidence for scheduling coupling, not proof of specific USB link commands or exact burst grouping. No aggregate gain established.

## Restoration and limitations
Hub IN bMaxBurst=7 only, all other descriptor directions stock, no +3 register changes. Initial reenumeration hit 10 s global udev timeout and restored; 30 s retry succeeded. Final completed burst campaign restored both stock descriptors (OUT/IN 0/0), exact default 400-byte overlays and SuperSpeed enumeration, hub address 16. Last stock verified duplex 4.668 Gbit/s. Additional post-restoration regression was blocked by tool; not executed. Exact USB wire-level credit/ACK timing remains unknown. Next useful experiment: synchronized observations of both directions to quantify arbitration rather than blind register tuning.

Evidence: capture-* raw records, CSV/logs and summary.json, period-comparison.json, build and analysis scripts, emulator verification logs, exact overlays.
