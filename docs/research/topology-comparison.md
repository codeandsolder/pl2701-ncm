# Matched topology comparison — 2026-12-05

User requested return to aggregate physical throughput rather than host CPU optimization. Baseline completed without firmware changes, same stock descriptors and exact V9b overlay, both 5000M, raw interface5 unbound, verified bank discovery and idle before/after. FE direct 4-1 on xHCI04:00.3; FC hub 6-2.3 on xHCI04:00.4. Empty root port usb6-port1 on 04:00.4 reports hotplug; physical connector location unknown. usb4-port2 also empty, same controller as FE. usb2 ports are reported not used and may not be externally accessible.

512 MiB/dir, DMA, depth8, byte-verified common RX interval:
| Chunk | FE->FC one way | FC->FE one way | Duplex Gbit/s |
|---|---:|---:|---|
| 64 KiB |2.418|2.427|4.681/4.660/4.683|
|256 KiB|2.396|2.424|4.625/4.622/4.628|

Historical direct/direct (both 04:00.3) 256KiB/depth8 stock4KiB FIFO 5.193 Gbit/s; 8KiB partition 5.271/5.272. Different firmware revision; matched topology comparison pending. Prior descriptor/partition sweeps did not raise hub aggregate. No repeat until topology changes.

Next physically move ONLY hub-connected FC cable end to a direct SuperSpeed port, ideally 6-1 on independent xHCI04:00.4, leave FE 4-1 and other hub equipment in place. If no independent physical port accessible, 4-2 same-controller direct/direct useful as matched control. Check actual topology after move; system reports root port numbers not exterior labels. Run build.sh as jan and compare.sh direct-direct-stock as root; topology-independent bank discovery verifies exact V9b/idle. No persistent module installed. Temporary build outputs removed after baseline. Rebuild before next run. Raw baseline log direct-hub-stock.log.

## Direct/direct result (2026-12-05/06 local)
User moved FC from hub 6-2.3 to direct 6-2 (adapter negotiates 5000M). Independent xHCI04:00.4 and FE 4-1 on04:00.3. Exact stock V9b and stock descriptor verification, same physical bank mapping.
| Chunk | FE->FC one way | FC->FE one way | Duplex Gbit/s |
|---|---:|---:|---|
|64 KiB|2.681|2.639|5.174/5.126/5.157|
|256 KiB|2.684|2.645|5.144/5.145/5.148|
Matched 64KiB mean4.67467->5.15233 (+10.22%), 256KiB4.625->5.14567 (+11.26%). Physical gain, no firmware change. Removal of hub also removed its other USB devices from this host; cannot separate hub latency from other hub traffic in this intervention.

## Partition and transfer-size optimization
Both RNDIS interfaces detached during all partition comparisons, original descriptor0/0. FD31=4/2/0 for 4/6/8KiB per direction, FD30=5/10 resets, idle guard and readbacks. Order 4/8/6/4/6/8/4, each 512MiB/dir, 64/256KiB depth8.
| Primary FIFO | 64KiB duplex Gbit/s | 256KiB duplex Gbit/s |
|---|---|---|
|4KiB|5.172/5.163/5.175|5.149/5.150/5.148|
|6KiB|5.240/5.240|5.282/5.282|
|8KiB|5.244/5.244|5.296/5.296|
8KiB with 1GiB/dir: 256KiB depth8 5.307/5.308; 512KiB depth4/6 both5.319; 1MiB depth3 5.324 (2.656+2.669, rounded). All verified. Larger transfer length adds little beyond 256KiB. Best 5.324 vs matched hub 4.675 +13.9%, different FIFO and transfer geometry, not a pure topology effect.

## Burst experiment
Original stock 256KiB duplex5.144/5.145, A2.677/2.684 B2.646/2.643. FC IN-only bMaxBurst7: A2.716 both, B2.644/2.635, duplex4.725/4.726. Clear regression under duplex despite small forward improvement. No +3 MMIO changes. Initial storage-use guard transiently failed after enumeration; bounded settle added. Subsequent harness dynamic-scoping bug clobbered target port, corrected by local loop variables; wrong-port partial case excluded. FE IN8 reenumeration did not complete as expected; cleanup restored both root ports to stock0/0, verified exact original overlay. Other burst combinations not measured. No further burst experiments unless independent new hypothesis.

Final stock FD31=04, stock both descriptors0/0, exact overlays verified, RNDIS/MSC/HID bound, raw unbound, module unloaded. FE4:8, FC6:34. Final stock 64KiB one-way2.688/2.667, duplex5.182/5.183/5.117; 256KiB one-way2.682/2.641, duplex5.160/5.158/5.158. No NOR changes. Best8KiB config not left active since it removes RNDIS allocation. Raw logs preserved; build outputs removed. Next isolate packet-engine credit behavior on direct/direct, explore whether physical FIFO scheduling can exceed 5.3 rather than re-running host CPU tuning.

## 2026-12-06 — direct/direct packet service and arbitration

Both direct 5000M links, FE 4-1 xHCI04:00.3, FC 6-2 xHCI04:00.4.
Best previous 5.324 Gbit/s remains the record. New characterization
does not establish a throughput improvement beyond it.

Finite tests (../finite-drain/capture-direct-stock,
capture-fill-guarded-direct, capture-credit-direct; 1536 verified
trials): one 4KiB receive TD mean packet cadence 3.0496/3.0190us,
median 3.0122us both. Four 1KiB TDs mean 5.4942/5.7098us.
Guarded first-ready to full 4KiB, one TD median 6.626781us in both
directions, i.e. 2.209us per additional packet. Split four TDs
16.868/16.467us. One vacancy refill with same TD 2.81136us both,
separate TD 4.21704us both. Thus output service is slower than
available-space admission even with a prefilled FIFO.

Balanced stock partition burst sweep (burst-balanced.log):
stock uni 2.681/2.642, duplex5.157; IN2 2.710/2.748,4.355;
IN4 2.721/2.740,4.490; IN8 2.714/2.737,4.512;
OUT8 2.606/2.638,5.132; stock restored 2.695/2.636,5.135.
All byte verified, 12GiB. Only companion descriptors changed;
no undocumented +3 register tuning in this sweep.

12 capture campaigns under ../fast-register-trace/capture-direct-
{stock,both-in8,stock2}-{4k,8k}-{events3,fast}, 4224 captures,
96GiB verified; see per-campaign summary.json and analysis.txt.
Stock4KiB duplex event cadence 3.1834/3.2014us, idle bit5 1.48/.69%;
stock8KiB 3.1394/3.1455us, idle 0/0 observed; IN8 4KiB
3.6515/3.6611us, idle10.2/9.07%; IN8 8KiB 3.6411/3.6579us,
idle5.95/7.9%. IN8 has median2.410/2.611us but p95 6.024us.
8KiB stock repeat mean3.1402/3.1280us, host2.618/2.630Gbit/s.
Event-derived throughput agrees with host within roughly1%.
These are packet count transitions, not direct physical ACK/credit
timestamps. Stock service limit persists when the FIFO is nonempty;
IN8 adds starvation, and extra FIFO capacity does not fix that.
No evidence for a shared 500MB/s serialization bottleneck.

asym-geometry.log: independently varied TX/RX transfer sizes and
depths, 8KiB FIFO and all 1024B sequences/interiors verified, 30GiB.
Stock 256/256KiB 8/8 5.311/5.311/5.301/5.295;
256/64 5.273/5.265; 256/32 5.201/5.190; 256/16 5.039/5.032;
256/8 4.769/4.763; 64/256 5.292/5.285; 32/256 5.249/5.248;
16/256 5.131/5.138; 64/64 5.270/5.253.
IN8 256/256 4.525/4.524; 256/64 4.494; 256/32 4.518;
256/16 4.518; 256/8 4.525; 64/256 4.505; 32/256 4.448;
16/256 4.385; 64/64 4.500. Shorter RX TDs cannot rescue IN8.

Renumber primary IN89 to IN82, keeping physical FC80/FE80 slots,
OUT08, packet size, types, and partition unchanged. build-renumber.py
produces 148B descriptor hook in 400B V9b overlay, SHA256
20e2446357b2f1f9d2f7833c36d29a15125a1b8ac2dfd651abb89666468cb27f.
Ghidra 4608 descriptor +18 write boundary checks passed.
renumber.sh, renumber-map.c and renumber-select.c implement guarded
live remap, descriptor reenumeration, readback, both directions
1024B pilot, three duplex and two one-way 512MiB cases per config.
Stock IN89 5.154, IN82 5.160/5.162/5.162, uni2.694/2.643.
IN82 burst8 4.514/4.514/4.502, uni2.719/2.735. Endpoint-number
arbitration not the cause. Full stock recovery verified. No flash.
Both banks primary IN=9, cached IN89, burst0/0, exact default overlay,
FD31=4, RNDIS/MSC/HID bound, raw unbound. No further reconnect needed.
2022 vendor ROM config path identical; cold PHY constants differ,
not established as an optimization. Earlier ISO 0.262Gbit/s is
four 1024-byte packets per 125us, not one.
Next: compare independent non-AMD xHCI implementation or capture
physical SuperSpeed transactions (ACK/NumP, NRDY/ERDY, link commands).
Do not conflate FIFO count transitions with these protocol events.
Investigate documented or reverse-engineered controller scheduling
controls only after isolating host vs device contribution.
