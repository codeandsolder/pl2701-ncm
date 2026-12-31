# Finite FIFO service, credit return and iterator I/O — 2026-12-05

Asus FE direct 4-1 xHCI04:00.3; FC hub 6-2.3 xHCI04:00.4. V9b resident loader, stock FD31=04. Both 5000M. No NOR writes. Previous capacity sweep already established 4 KiB directional primary FIFO; do not repeat it.

## Finite drain
Reuse verified event3 overlay (exact bytes, no new firmware code). Prefill 1/2/4 KiB, complete all source traffic, verify mirrored head count 04 and full flag for 4KiB; asynchronously arm trace and submit receiver after 300/500us. Single 1/2/4 KiB TD or four 1KiB TDs preposted. Every byte verified, final idle before next trial. Stock pilot16 and 512 trials per stock/hub-IN8, 64/cell. Complete state03 event counts required; accept prior state00 (fleeting04 under burst), exclude FF initial state and non02 exit. Earlier strict prior04 filter biased burst samples; corrected in analyze.py. Timer low-byte modulo may hide a whole wrap; no sequential host submits. Do not equate state events to wire ACKs.

| Destination | One 4KiB TD stock mean us | 4 x 1KiB stock | One 4KiB hub-IN8 | 4 x 1KiB hub-IN8 |
|---|---:|---:|---:|---:|
| FC hub | 3.3893 | 5.9563 | 2.2424 | 5.5766 |
| FE direct | 2.9935 | 5.5234 | 3.0178 | 5.3177 |

Complete 4-packet captures stock FC single/4: 60/62 of64; FE61/62. Burst8 FC62/58; FE60/61. Burst8 FC finite drain equivalent ~3.65Gbit/s, sustained 2.69 from prior work. TD boundary is expensive even with all receives queued.

## Finite fill
New v14 fill (2072 emulator cases); v15 guarded fill (2080 cases) requires initially observing idle20, otherwise late-arm status4; v14 late captures had 4–5 tick spuriously short spans, superseded by v15. Wait first ready04 then FD3F/E bit2 full, capture full 16-bit timer, shared 2048 unsuccessful poll bound. No destination receive until source and trace complete; full and both mirrored head counts checked; every 4KiB verified after drain. 16 pilot +512 v14 stock +512 each guarded stock/hub-IN8.

Guarded fill median first-ready-to-full (three additional packet admissions) us:
| Source | One TD stock | One TD hub-IN8 | Four TDs stock | Four TDs hub-IN8 |
|---|---:|---:|---:|---:|
| FE direct | 6.627 | 6.627 | 22.190 | 16.667 |
| FC hub | 7.631 | 7.631 | 18.876 | 17.471 |

One TD capture successes 124/118 stock and124/125 burst8 of128. Split TD samples much more variable, host load confounds differences between configurations. The one-TD modal intervals imply ~2.21/2.54us per subsequent admission; not sustained line rate.

## Single vacancy/refill
v16 read-only credit overlay (2080 emulator cases), full initial guard, full bit2 falling and rising timestamps with same bounded timer capture. Prefill four packets, queue fifth and verify pending after 2ms; alternatively one 5KiB source TD blocked mid-TD. Arm, submit exactly one 1KiB destination read, verify fifth source packet completed, full flag returned; drain remaining four packets and verify all5KiB. Pilot8 then512 per stock/hub-IN8 (128/cell).

| Config | Direction | Same TD median us | Separate TD median us | Success same/separate |
|---|---|---:|---:|---:|
| stock | FE->FC | 2.811 | 4.217 |112/122|
| stock | FC->FE | 3.213 | 4.418 |111/125|
| hub-IN8 | FE->FC | 2.811 | 4.217 |114/123|
| hub-IN8 | FC->FE | 3.213 | 4.619 |103/126|

All payloads passed including missed trace captures. Refill interval is full flag vacancy-to-full, not measured link credit/ACK time. Receiver descriptor burst changes finite drain but not modal source refill. Both links can service faster in isolation than sustained pipeline, suggesting credit turnover / scheduling interplay, no confirmed new hardware setting to raise aggregate.

## Host improvement
Native read_iter/write_iter gathers/scatters into existing coherent buffers, no extra staging and no per-iovec USB TD. Partial iterator copy accounted exactly, failed submit reverts consumed iterator.
Old/new modules W=1 built managed sccache, same userspace workload128MiB each direction, scalar receive.
| TX layout | Old aggregate | New aggregate Gbit/s |
|---|---:|---:|
| scalar 64KiB |4.684/4.685|4.684/4.686|
| 64x1KiB|2.619/2.612|4.687/4.687|
| 16x4KiB|4.233|4.534|
| 4x16KiB|4.488|4.679|
Repeated 1KiB vectors +79.2%, process user+sys 0.570/0.585 ->0.153/0.129s for same bytes (~76% reduction). Larger-vector results single samples. 1GiB/dir both TX/RX vectors4.631; metadata64MiB/dir1.441; concurrent payload256MiB/dir+metadata64MiB/dir3.285 common aggregate. Odd tails and fault prefix recovery both directions both queues passed; lifecycle both ends and USBDEVFS_RESET passed, post-reset scalar4.670. Optional bus trace tool command blocked, no measured URB counts. Exact data verified throughout. Research summary committed research/PL2701-QUEUE-TIMING.md and driver README/STATUS updated.
Final raw regression after module unload and reset: exact stock overlay and both descriptors0/0, RNDIS/MSC bound, stock 512MiB one-way2.365/2.383; duplex4.600/4.552/4.610. Slightly lower than best baseline, cause unisolated; no raw hardware gain claim. No physical reconnect required.
Raw records, CSV, summary.json, full timestamp-summary.json, code images, generator scripts, Ghidra logs, iterator-*.log and harnesses retained here. Next physically remove the hub to isolate topology effect. Do not repeat previous burst/partition sweeps absent new hypothesis.
