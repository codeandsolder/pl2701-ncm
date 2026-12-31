# Host queue geometry and packet boundary experiments — 2026-12-05
## State
V5 already programmed and full NOR verified by preceding session, but not loaded: capture-paired 6:8 mode6 rejects old fingerprint, V4 capture mode1 succeeds. Both ports still 5000M, direct 4:57 and hub 6:8. No MMIO writes or flash changes in this session. Physical simultaneous cold disconnect/reconnect needed before V5 paired modes.
## Queue depth
Derived queue-geometry.c from existing bridge-loop.c for independent TX/RX queue sizes and arbitrary SS URB lengths (only SS mode; no probes in this experimental runner). Full byte and sequence verification, DMA, 256MiB per direction, common receiver interval.
| URB | TX/RX outstanding | duplex Gbit/s |
|---:|---:|---:|
|64KiB|8/8|4.678|
|64KiB|1/16|4.207|
|64KiB|16/1|4.225|
|64KiB|2/16|4.670|
|64KiB|16/2|4.562|
|64KiB|4/16|4.680|
|64KiB|16/4|4.670|
|64KiB|16/16|4.679|
|256KiB|1/8|4.271|
|256KiB|8/1|4.276|
|256KiB|8/8|4.615|
|64KiB|8/8 repeat|4.679|
One outstanding URB costs about 8–10%; four or more either side reaches plateau. 64KiB x8/8 is best compact default in current hub topology. No evidence larger host queues fix remaining ceiling.
## Packet boundary
Sweep of arbitrary sizes 64..16384 at depth32 per side, 4096 transfers each. Longer single repeats 32768 transfers show small-transfer host completion rate varies strongly, so use three interleaved repeats for controlled comparison. At 1024/1025/4096/4097/16384/16385 16384 transfers each, at 65536/65537 4096 each. Every transfer byte and sequence verified. Median Gbit/s (3 runs):
| aligned size | aligned | plus one byte | relative |
|---:|---:|---:|---:|
|1024|1.194|1.318|+10.4%|
|4096|2.232|2.066|-7.4%|
|16384|2.384|2.340|-1.85%|
|65536|2.419|2.385|-1.41%|
1024+1 result varies and is not a robust physical packet-overhead measurement: initial short sweep gave opposite sign, host URB completion dominates. Large-URB short-tail penalty small and reproducible. Arbitrary short packets traverse cable correctly. Do not equate URB timing with physical packet timing.
## Idle latency
channel-rtt.c derived from bridge-loop's 4-transfer echo probe, parameterized primary/secondary and payload size. 2000 probes each, period1ms, preposted both IN URBs, echo immediately on callback. All payloads verified. Values are host application RTT across two cable traversals, not link-layer credit RTT.
| channel | bytes | median us | minimum us | p95 us |
|---:|---:|---:|---:|---:|
|1|64|61.8|39.1|81.3|
|1|512|62.0|47.0|78.9|
|1|1024|67.7|54.6|105.7|
|2|64|62.0|41.3|85.2|
|2|512|63.3|43.3|96.5|
|2|1024|67.8|54.7|116.6|
|1|1025|74.3|59.0|170.0|
|1|2048|83.1|63.5|410.4|
|1|4096|101.9|76.0|476.2|
Latency tails variable due host load; tiny idle RTT nearly identical both channels. Prior loaded-secondary degradation remains.
## Artifacts
queue-geometry.c and channel-rtt.c experiment-specific derivations; sweep.log, latency.log, repeat.log. No need for persistent copies of compiled executables. Next: cold boot V5, all paired modes then analyze source/full/destination status association. No new firmware programming required.
