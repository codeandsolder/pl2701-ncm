# Confirmed PL2701 FIFO partition — 2026-12-04
V2 active after cold boot (Bus004 Device016, both hosts SuperSpeed).
FD31 controls common split of both directional banks. Lower tested values 00..05: primary raw capacity=(8-value)*1024, RNDIS capacity=value*1024 inferred for 00..03; RNDIS 04 and 05 directly verified. Upper bits individually (14,24,44,84) read back 04, so no independent direction setting via these bits. Secondary vendor remains 1024 bytes in every tested configuration.
Live change without FIFO reset can corrupt payload and leave pointers stale. 05 happened to work both directions but 03 gave corrupt data at 4096 boundary, RNDIS anomalous 16KiB accepted, subsequent drain timeout. Restored baseline and drained test payload. 03 with raw channel alone before reset also timed out. Required sequence: stop traffic, detach RNDIS both sides, drain, set FD31 with verified prior value, write FD30=05 then FD30=0A (stock firmware writes; both self-clear to zero), test, restore 04 and reset again. Host fifo-reg-reset.c adds restricted reset support. drain-raw.c discards only synthetic test payload; no user traffic used.
## Verified benchmark (128 MiB each direction, 256KiB chunks, depth16)
| FD31 | primary KiB | secondary KiB | forward Gbit/s (receiver) | reverse Gbit/s (receiver) |
|---|---:|---:|---:|---:|
|04|4|1|2.711|1.302|
|03|5|1|2.719|1.286|
|02|6|1|2.723|1.276|
|01|7|1|2.724|1.271|
|00|8|1|2.725|1.300|
All larger capacities verified via exact fill/drain both directions with primary and secondary filled concurrently. Sequence and byte checks passed each throughput run. FIFO capacity alone is not limiting steady throughput. RNDIS not exercised at 00..03 in successful reset-assisted sweep.
Full sweep result SentinelX job_ab2ad1ec764e exit0, duration 57.09s. No flash writes. Both RNDIS drivers rebound; FD31 restored 04, FD30 zero. Cross-direction transfer of bank capacity not established. Next investigate SS burst scheduling and per-endpoint hardware controls; no need to enlarge buffers for present throughput.
