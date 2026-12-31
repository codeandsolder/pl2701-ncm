# Matched endpoint configuration and duplex FIFO sweep
Date 2026-12-05 local. Both ends cold-reconnected and verified 5000M; originally port1 dev31/port2 dev30, both xHCI 04:00.3. V3 active, selector zero, FD31=04. Single process bridge-loop (512MiB per direction, 256KiB x8) copy 2.687 uni / 5.185 duplex, DMA 2.625 / 5.193. xHCI PORTLI counters zero both physical ports.
## Matched burst tests
Endpoint +3 (FC43/FE43/FC83/FE83) 01 or 03 with matching bMaxBurst (selector B1/B3) worked on both same-host sides, unlike prior 03 with stock descriptor on Asus/Wyse. 128MiB forward/reverse 2.710/2.755 and 2.489/2.749 respectively. This is a candidate burst-related configuration, not proof of actual register semantics or physical on-wire bursts. Host topology changed since earlier failed experiment, so do not ascribe prior stall solely to mismatch.
Full bank (FD31=00, RNDIS detached, reset FD30=05 then0A), descriptor bMaxBurst and +3 matching:
| packets | forward Gbps | reverse Gbps | duplex aggregate Gbps |
|---:|---:|---:|---:|
|1 baseline 4KiB|2.687|2.641|5.186|
|2 8KiB|2.684|2.736|4.349|
|4 8KiB|2.697|2.748|4.455|
|8 8KiB|2.715|2.740|4.451|
|1 restored 4KiB|2.711|2.655|5.168|
All 512MiB sequence+byte checks passed. Job job_ebab2941ccfe success. Logical reenumeration both ports successful for all settings; restored selector 0, +3 all0, FD31=04.
Isolation test 512MiB each direction, identical benchmark: baseline 5.173; 8KiB bank only5.256; four-packet descriptor only 4KiB4.470; matched +3 with 4KiB4.478; four-packet descriptor only 8KiB4.483; restored5.189. Duplex regression follows advertised burst, not allocation or +3 setting. Likely host scheduling interaction; actual wire bursts not observed.
## Controlled duplex partition
All RNDIS detached; stock descriptor +3=0. Forward/reverse order FD31=4,0,7,1,6,2,5,3,4,3,5,2,6,1,7,0,4; reset pointers after every change, 512MiB each direction.
| primary KiB | duplex rates Gbit/s |
|---:|---|
|1|1.476 / 1.476|
|2|2.689 / 2.687|
|3|4.591 / 4.591|
|4|5.191 / 5.192 / 5.195|
|5|5.242 / 5.240|
|6|5.257 / 5.250|
|7|5.268 / 5.268|
|8|5.271 / 5.272|
Window-limited at <=3KiB; equivalent slot reuse latency about 11–12us if throughput = window / latency; not a direct measured physical RTT. >4KiB gives diminishing returns. Full allocation improves aggregate by ~1.5%, sacrifices RNDIS. Restored FD31=04 and rebound RNDIS. No new flash writes.
## Secondary low-rate RTT experiment
bridge-loop.c adds optional P:PERIOD_US:COUNT (64 byte payload request on 0a -> peer8b, echo back; full payload+seq validated, all 4 transfers complete before reuse; timestamps from shared context, report samples wholly inside bulk overlap).
Idle 1000 probes at 1000us minimum53.5us, median68.2us, mean134.3us, p95 543us, p99 1358us, max2533us. Under 2GiB full duplex primary bulk and 4000 probes 1000us, 1832 probes wholly inside overlap: bulk4.062 Gbit/s, mean2063us, median264.6us, p95 14460us, p99 19836us, max64487us. At10000us 400 probes all in overlap: bulk4.231, mean8533us, median9948us, p95 18293us, p99 21673us, max79314us. Baseline without probe5.147Gbit/s, all payload checks passed. Even low-rate secondary activity hurts primary; do not use as fast ACK/control lane based on this evidence. Shared event loop and system load may contribute; this is not isolated on-wire arbitration.

## Separate xHCI functions
After physical reconnect: Asus 4-1 direct on 04:00.3, 6-2.3 through USB3 hub on 04:00.4, both 5000M. V3 selector0 FD31=04. bridge-loop 256KiB depth8 copy 512MiB A->B 2.392 Gbit/s, reverse2.427; DMA 1GiB each direction common2.238+2.390=4.628 Gbit/s. Exact payload/sequence checks pass. Separate xHCI functions alone do not remove throughput plateau; added hub/shared uplink and host load confound direct comparison. V4 trace firmware installed after measurements; whole flash verified, activation requires cold boot.
