# Replenishment-limited packet trains — 2026-12-06

## Outcome

No new continuous peak above 5.324 Gbit/s. New experiments isolate a
replenishment limit: with 8KiB initially full and source backpressured,
IN8 starts at ~2.2us/packet (near the finite serialization limit),
but converges to ~3us as the receiver consumes the initial buffered
data. Replenishment time is essentially independent of IN or matching
OUT burst advertisement. Using separate raw and RNDIS pass-through
paths in opposite directions does not escape the limit. Both direct
AMD xHCI connections remain FE 4-1, FC 6-2. Actual physical link
credit transactions and host-vs-device responsibility remain unknown.

## Full-flag recovery

V19 overlay full-transitions.bin (213B trace body), FD3F/FD3E bit2,
128 timestamped [TH0,TL0,flag] records, bounded 2048 unsuccessful polls.
Full rollover-aware timer snapshot. Ghidra 2064 mocked cases passed,
no MMIO writes. Refill.c derives from finite-drain credit.c; fill 8KiB,
queue exact additional 1/2/4/8KiB as same TD or separate TD,
verify pending source and full FIFO before releasing one destination
TD; verify all bytes, final full flag, drain exact 8KiB tail. Analyze
first observed vacancy to last observed full, also cumulative vacancy
time and episodes. This is a joint drain/refill window, not directly
the physical source transmission duration. Complete trace selection
requires initial/final full and at least one vacancy.

4096 trials, 1024 per config, 64/cell, plus64 pilot. Complete traces
stock963, IN8 1006, matched8 1011, stock repeat1011. All data verified.
Same-TD median first vacancy to last full (two directions):
| released KiB | Stock | IN8 | matched IN/OUT8 | stock repeat |
|---|---|---|---|---|
|1|2.410/2.811|2.410/2.811|2.410/2.811|2.410/2.811|
|2|5.623/6.024|5.422/6.024|5.422/6.024|5.623/6.024|
|4|12.049/12.250|11.848/12.250|11.848/12.250|11.848/12.250|
|8|23.897/24.097|23.696/23.897|23.696/24.097|23.696/24.097|
Separate-TD recovery is longer: stock 4.016/4.217us for1KiB,
25.202/25.503us for8KiB, with virtually identical matched8 medians
3.815/4.217 and25.101/25.302. Full flag may recover several times,
especially stock same-TD 2KiB. Refill window does not improve with
descriptor changes. See capture-{stock,in8,matched8,stock2}/summary.json.

## Finite packet trains

train.c uses existing events3 trace, same exact backpressured source
TD containing capacity + N full packets; receive N in one TD,
then verify remaining capacity after full flag recovery.
N=8,16,32,64. 2048 trials, 512/config, 64/cell, plus32 pilot.
Complete traces 511/511/508/499 for stock/IN8/matched8/stock repeat.
One matched8 trial33 trace had zero events; original harness rejected
before final tail drain. Known exact overlay, D1/zero latch, full
forward FIFO and empty reverse checked. recover-train.c verified the
entire8KiB synthetic tail (index33 and offset16384), then cleared
completed trace. Resume starts at33; first33 successful rows retained,
no rerun of completed stock/IN8. train.c now accepts empty trace
as a timing miss while still verifying/draining all data.
Original/resumed raw data preserved in capture-train-matched8.
All actual payloads verified, including recovered trial.

|64-packet train| first7 mean us FE->FC/FC->FE | last7 mean us |
|---|---|---|
|stock|3.014/3.024|2.993/3.091|
|IN8|2.203/2.177|2.991/2.964|
|matched8|2.210/2.195|3.025/2.979|
|stock repeat|3.022/3.033|2.993/3.055|
IN8 16-packet train last7 mean2.204/2.231us; 32-packet train
last7 2.996/2.990us. Full trace subset requires exact event count
and valid states. Event periods are count transitions, not direct
wire timestamps. Result supports depletion of initial buffer;
backpressure/replenishment dynamics, not an intrinsically slow
output serializer. Neither matched OUT8 nor the larger FIFO fixes
steady refill rate.

Capacity sweep with both IN8, full initial 2/4/6/8KiB, same
source TD, N8/16/32/64, 32 trials/cell:1024 trials, complete1012.
|KiB|64-packet first7 us|last7 us|
|---|---|---|
|2|4.509/4.518|4.862/4.894|
|4|2.650/2.625|3.087/3.044|
|6|2.172/2.195|2.988/3.002|
|8|2.301/2.191|2.992/2.980|
The initial-buffer advantage scales with capacity. No new sustainable
rate beyond prior best. Do not equate exact credit latency to these
count/full-flag intervals.

## Independent pass-through paths

dual-fifo.c uses raw OUT08/IN89 and RNDIS OUT02/IN83,
negotiates RNDIS INIT/filter on both claimed 0/1 interfaces, and
uses 1024B valid RNDIS messages (980B Ethernet frames) with
sequence stamps and complete payload verification. Deliberate
large aggregation exceeds negotiated max3/16384; benchmark only.
4KiB+4KiB stock split, 128KiB DMA TDs depth8, 512MiB per direction
(or256MiB per path in four-flow case). 30 runs,30GiB verified plus
192MiB pilot. All rates aggregate USB data including RNDIS headers.
|Path|stock (two runs)|raw IN8|stock repeat|
|---|---|---|---|
|raw only|5.166/5.167|4.506/4.506|5.167/5.165|
|RNDIS only|5.168/5.166|5.180/5.179|5.167/5.150|
|A raw B RNDIS|5.168/5.160|4.739/4.738|5.165/5.163|
|A RNDIS B raw|5.165/5.169|4.767/4.768|5.151/5.164|
|both saturated|3.740/3.744|4.640/4.633|3.740/3.735|
Crossing physical FIFO paths does not avoid penalty. RNDIS-only
unchanged when idle raw IN8 endpoint exists. Thus active endpoint
service matters, not simply presence of changed descriptor.
No independent-credit workaround demonstrated.

## State and next step

Final exact stock V9b overlay, FD31=4, both raw descriptors0/0,
OUT08/IN89, FE4:39 FC6:63, both5000M, RNDIS/MSC/HID bound,
raw unbound. Final 512MiB/dir256KiB/depth8 DMA5.148Gbit/s verified.
All host builds via managed sccache strict warnings; no NOR changes.
Source/scripts/raw traces preserved; temporary executables removed.


The critical next discriminator is actual controller/credit behavior:
move one end to a genuinely different xHCI (NVIDIA root USB2 if
accessible, otherwise Intel/Renesas/other host). Compare same
finite train, full recovery, and duplex measurements. A physical
SuperSpeed protocol trace is needed to distinguish device NumP/NRDY
or host scheduler delay. Do not repeat burst-length or TD geometry
sweeps without a specific new mechanism. No speculative register writes.
