# V6 live independent endpoint burst investigation — 2026-12-05
## Activation and method
V6 physically active, distinct F210 fingerprint confirmed both ends after re-enumerating stale direct 4:67 (EP0 serial read initially LIBUSB_ERROR_IO). Hub 6:18 active immediately after cold boot. All paired modes preserved; mode10 392-byte valid capture. Both links5000M, direct4-1 on xHCI04:00.3, hub6-2.3 on04:00.4. No flash writes in this session. Independent OUT08/IN89 bMaxBurst codes 0..7, per-port via selector and targeted reenumeration, cached descriptors checked before and after each run. Stock +3 hardware fields0 throughout. FD31=04 unless fullbank. 64KiB depth16 DMA, 2GiB per direction, 5 captures of each mode8/10/11, exact sequence+payload verification.
## Individual and combined advertisement
| direct OUT/IN, hub OUT/IN (encoded) | forward/reverse common Gbit/s | aggregate | forward FIFO full/idle% | reverse full/idle% |
|---|---:|---:|---:|---:|
|0/0,0/0 (same-session confirm)|2.305/2.370|4.675|see confirm summary|see confirm summary|
|0/0,0/3|2.592/1.976|4.568|1.15/1.04|0/7.60|
|0/0,3/0|2.302/2.362|4.665|21.56/0.94|0/4.69|
|0/3,0/0|2.230/2.368|4.598|5.00/1.77|0.21/5.42|
|3/0,0/0|2.322/2.355|4.676|23.96/0|0.31/3.75|
|0/3,0/3|2.163/2.067|4.230|0.10/8.12|0/11.56|
|3/0,3/0|2.330/2.363|4.693|22.71/0.10|0.73/4.48|
|0/0,0/1|2.122/2.055|4.176|19.90/1.15|0/6.56|
|0/0,0/7|2.642/2.058|4.700|1.56/2.71|0/6.15|
|0/7,0/0|2.233/2.376|4.609|1.35/2.29|0.73/5.00|
IN endpoints account for duplex regression and direction shift. Both OUT essentially neutral. Hub IN8 favors forward, near unchanged aggregate. Actual xHCI endpoint context dump confirms hub IN burst7, all other relevant endpoints burst0; not just descriptor cache. No direct observation of physical USB transaction/ACK timing, host scheduling inferred.
## Confirm and full bank
512MiB unidirectional per test then 2GiB per direction duplex, same raw benchmark and paired capture.
| config | uni forward/reverse | duplex forward/reverse | aggregate |
|---|---:|---:|---:|
|4KiB stock|2.420/2.426|2.305/2.370|4.675|
|4KiB hub IN8|2.699/2.426|2.628/2.040|4.668|
|8KiB stock|2.422/2.426|2.344/2.376|4.720|
|8KiB hub IN8|2.704/2.398|2.645/2.061|4.706|
8KiB RNDIS detached with reset FD30 05/0A; restored split and RNDIS afterward. Full bank adds little, no evidence of capacity limitation above4KiB. Root ports U0, link counters zero. Per-device U1/U2 control not exposed on current kernel; no LPM setting changed.
## Actual TCP
Generalized test-net.sh in rom-analysis/experiments/20261205-rawtun/ to discover exactly two cable VID/PID/serial matches at SS; same TUN/VNET GSO DMA split, MTU1500,128KiB flush0, TX8/RX12, default fq_codel and qlen500. Corrected initial shell syntax issue before running. Temporary namespaces only; 5s iperf3 plus1s omit each, receiver Gbit/s:
| config | uni forward | uni reverse | duplex forward/reverse | aggregate | idle/load RTT mean ms |
|---|---:|---:|---:|---:|---:|
|stock|2.39|2.42|2.25/2.23|4.48|0.207/7.912|
|hub IN8|2.69|2.42|2.24/2.10|4.34|0.283/8.745|
All runs zero TCP retransmissions, TUN error/drop counts zero, both endpoints exact record/batch totals agree, all pings delivered. No new independent application payload hash in TCP run; raw tests byte-verified. 12.6% forward-only TCP gain. Asymmetric setup not preferred for balanced duplex. Current topology only; hub effect and scheduling not generalized to other hosts.
## Final
V6 active, no new flash writes. Selector0, FD31=04, FD35/36=20, +3 fields zero, cached descriptors all0, both RNDIS bound and SS. Final256MiB duplex4.682 Gbit/s; paired capture valid. Four targeted port disable flags0; no netns left. Source scripts burst-independent.sh, burst-independent-confirm.sh, burst-independent-fullbank.sh, burst-independent-tcp.sh; logs/raw traces and summary JSON in captures/20261205-independent{,-confirm,-fullbank,-tcp}. Compiled artifacts removed. Next worthwhile comparison direct-to-direct on different controllers without hub; current V6 can test immediately. For practical use default burst1 for balanced duplex, hub IN8 for persistent forward-heavy workload in this topology (requires reenumeration, not dynamic live switch). No new firmware needed.
