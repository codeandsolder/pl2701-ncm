# Finite drain contention and idle residence — 2026-12-06

## Outcome and topology
Best continuous raw duplex record remains 5.324 Gbit/s (previous turn).
Both cable ends still direct AMD Renoir xHCI, FE 4-1 on 04:00.3,
FC 6-2 on 04:00.4. Stock restoration final FE 4:29 FC 6:53,
FD31=04, stock bMaxBurst0/0, exact original V9b overlay, ordinary
bindings and raw interface unbound. Final verified duplex5.134.
No NOR writes or physical reconnects. All new binaries compiled
managed sccache clang with strict warnings.

Asus GA401IV has NVIDIA TU106 xHCI 10de:1ada at PCI01:00.2,
root USB1/2, plus AMD1022:1639. NVIDIA root ports report "not used";
external connector routing not confirmed. Type-C port0 currently
PD sink/device with partner, do not disturb power. Acer is same
AMD implementation. A direct SS connection on a different xHCI
is the next discriminating experiment. Earlier Wyse N4100 receiver
accepted ~2.72 Gbit/s one-way from Asus; Wyse sender slower. Not a
matched controller comparison.

## Finite prefilled FIFO with reverse stream
contention.c, run.sh, analyze.py. Both raw interfaces claimed,
RNDIS detached for both partitions. Fill target 4/8KiB, verify
full and mirrored head counts. For busy trials prepost eight
256KiB reverse RX and TX TDs, wait first reverse RX completion,
then arm existing event3 and submit target RX after 300/500us.
Verify all bytes and both flows; reverse callback window brackets
target arm and RX completion (not exact wire overlap).
64 pilot +1024 stock trials, 512 busy x2MiB=1GiB reverse
payload in main stock series; 128 trials per cell. All accepted data exact.
Trace selection requires complete packet count and valid states.
|FIFO|Direction|Idle reverse mean us|Busy reverse mean us|Complete idle/busy|
|---|---|---:|---:|---|
|4KiB|FE->FC|3.0027|3.0844|127/113|
|4KiB|FC->FE|3.0239|3.0881|126/127|
|8KiB|FE->FC|3.0076|3.0666|125/117|
|8KiB|FC->FE|3.0324|3.0911|126/128|
All medians 3.0122us. Reverse contention adds 1.9–2.7% mean,
not dominant turnaround. Modal gap persists when no reverse traffic.

## Matched burst experiment
matched.sh and cycle-root.sh: direct-root topology-independent
bank discovery, USB2 companion derived via peer sysfs link, exact
fixture/storage-use checks. Packed bMaxBurst fields (n-1) on both
physical primary endpoints. 8KiB FIFO and RNDIS detached for
all steady tests. 512MiB per direction, 256KiB TDs depth8, three
duplex and one each unidirectional per config. All verified.
|Config|Duplex Gbit/s|One way FE->FC/FC->FE|
|---|---|---|
|stock|5.309/5.237/5.309|2.718/2.687|
|IN8|4.517/4.519/4.519|2.711/2.726|
|matched2|4.309/4.370/4.370|2.721/2.740|
|matched4|4.497/4.496/4.496|2.725/2.722|
|matched8|4.478/4.512/4.512|2.719/2.738|
|stock restored|5.300/5.300/5.300|2.715/2.687|
Matching advertised OUT burst does not rescue IN8.
Initial run stopped at transient storage-use guard after FE
reenumeration; exact known selector cleared, targeted restore,
then retry with bounded targeted guard and udev settle.

Additional finite service 512 trials (64 per direction/load/config)
on full8KiB:
|Config|FE->FC idle/busy mean us|FC->FE idle/busy mean us|
|---|---|---|
|IN8|2.2409/2.2455|2.2496/2.2444|
|matched8|2.2031/2.2376|2.2278/2.2635|
All medians 2.2089us (~3.709 Gbit/s equivalent).
Complete counts IN8 62/58 and62/63, matched8 64/54 and64/61.
Full finite burst cadence near line ceiling persists with busy
reverse flow. Continuous loss thus involves FIFO availability and
transaction pacing, not a hard slower serialization engine.

## Transition tracer and corrected idle residence
V17 build-transitions.py 212B body, 192 timestamp/state records,
2064 emulator checks. Both stock and IN8 live campaigns (704
captures,16GiB exact) valid raw records but sampling aliases:
record save latency commonly skips 03->02->01 to 03->01.
Do not use full state dwell estimates or strict complete cycle
reconstruction. Retain as negative result. Initial restore after
IN8 blocked by unrelated global udev settle timeout. Original
overlay and partition restored by inner runner, both cached IN8
descriptors remained; verified identity/storage state, ran V18
IN8, then targeted restore with no global queue dependency.

V18 build-idle-transitions.py 213B body, 128 three-byte records
[TH0,TL0,bit5] with full rollover-aware timer snapshot. Tracks only
changes of IN bit5, avoids dense count-state recording alias.
2064 mocked Ghidra checks, no MMIO writes. 704 captures,16GiB
verified data. All 44 idle controls each bank bit5 set throughout.
Measured durations first observation to capture end (censored
edges excluded from complete dwell stats). Trace windows inside
common traffic interval. Measurement still polling-limited and
not actual physical NRDY/ERDY/ACK trace.
|Config|Host FC/FE Gbit/s|Observed idle FC/FE|Conditional nonidle Gbit/s|
|---|---|---|---|
|stock duplex|2.602/2.615|0/.02724%|2.602/2.61571|
|IN8 duplex|2.203/2.203|13.509/13.027%|2.54709/2.53296|
|IN8 unidir|2.685/2.656|5.949/6.310%|2.85484/2.83488|
Duplex IN8 complete idle episodes FC2715/FE2576, mean1.687/1.678us,
median1.6065us, p95 3.0122us, max7.8317us. Stock FC zero
observations; FE 5 complete episodes, 0.027%. Model stock per-lane
rate times IN8 nonidle fraction predicts aggregate ~4.525 Gbit/s,
actual4.406 vs stock5.217. Approx 85% of drop explained by extra
idle residence; remainder conditional service ~2.6% slower.
Do not infer physical wire timing or causal fraction with certainty;
bit5 is observed idle signal, instrumented sampling, not protocol.
Finite IN8 already demonstrates 2.21us service while reverse
traffic active. Prioritize avoiding recurrent depletion or
improving replenishment/credit turnaround.

## Sources and next
xHCI specification (https://www.intel.in/content/dam/www/public/us/en/documents/technical-specifications/extensible-host-controler-interface-usb-xhci.pdf) permits streaming beyond advertised Max Burst when only one active async endpoint.
Related PL27A1 datasheet rev1.4 (https://prolificusa.com/wp-content/uploads/2018/02/DS-27131201-PL27A1_V1.4.pdf)
documents independent PHY/device-controller and pass-through FIFO,
clock switch for attach/suspend; no scheduling register definition.
Actual controller contribution remains unresolved; test non-AMD
xHCI and compare exact same finite, sustained and idle traces.
No new peak throughput this turn. No speculative register writes.
