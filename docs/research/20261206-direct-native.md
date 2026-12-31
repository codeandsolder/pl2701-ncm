# Threshold-aware mapped-ring notifications

**Controlled live experiment**, 2026-12-06. Asus, direct FE 4-1
and FC 6-2, separate AMD 1022:1639 xHCI functions, both SuperSpeed,
stock 4 KiB forwarding partition and bulk descriptors.
No firmware or kernel USB core changes. This is native Linux fixture
performance.

## Mechanism

Previously every completed URB woke a mapped-step waiter, which
reacquired the ring lock and scanned the ordered prefix even if its
requested minimum was not ready. A 6-slot wait might schedule
the task six times for one useful step. Preserve the existing
stream/poll/fsync notification queues, and introduce a dedicated
mapped-batch wait queue and armed threshold for each direction.
Under the ring lock, arm the threshold after committing the prefix
and only if the required next prefix is not already available.
Completion checks it only when armed; once met, disarm and wake.
Directional mutex ownership prevents another step consuming that
prefix. The waiter checks the actual condition (including fault)
when entering sleep, so a completion before wait registration is
not lost. On return or interruption clear the threshold while
holding the ring lock. Fault/stop wakes both ordinary and batch
queues. Poll still reports any ready/free head slot, not the
batch threshold. A late successful wake may be spurious for a
subsequent wait; its condition is checked normally.

The private command interface, coherent mapping, geometry, prefix
semantics, local TX fsync and post-commit interruption accounting
are unchanged. No new stable ABI.

## Results

Compare the previous and threshold-aware modules (strict W=1
builds via managed sccache clang), each scalar, four-slot mapped,
six-slot mapped, three repetitions in alternating module order.
32 KiB payload slots, 8/8 ring depth; 4 KiB metadata slots.
Payload-only 512 MiB/dir, loaded 1 GiB/dir + 6000 verified 64B
metadata echoes requested at 10 kHz. All echoes fall within
the common receive interval; every payload byte verified.
Both modules tested at ordinary scheduling priority and then
at matched nice -10 for benchmark processes only, while other
compilation/RE jobs continue. CPU is child user+sys from
getrusage, not total host/IRQ CPU. Context switches measured
the same way, including the timeout wrapper.

| Matched nice -10, loaded | Baseline Gbit/s | Threshold Gbit/s | Baseline CPU-s | Threshold CPU-s | Baseline voluntary switches | Threshold voluntary switches |
|---|---|---|---:|---:|---:|---:|
| Scalar | 5.018–5.023 | 4.773–5.017 | 1.232 | 1.071 | 130782 | 129869 |
| Mapped 4/4 | 4.732–5.025 | 4.998–5.026 | 0.761 | 0.519 | 129632 | 32774 |
| Mapped 6/6 | 4.942–5.019 | 5.014–5.026 | 0.749 | 0.493 | 130429 | 21883 |

Six-slot threshold vs old six-slot: 34.2% less charged CPU,
83.2% fewer voluntary switches, same ~21818–21845 I/O calls.
Four-slot CPU reduction 31.8%, switch reduction 74.7%.
Relative to scalar baseline, six-slot threshold CPU ~60% lower
on this synthetic direct/direct workload. This includes the
previous mapped-ring benefit; do not combine percentages
from separate topology/host-load experiments.

| Matched nice -10, loaded | Baseline mean p50/p99 us | Threshold mean p50/p99 us |
|---|---:|---:|
| Scalar | 119.14 / 225.89 | 118.66 / 235.28 |
| Mapped 4/4 | 120.22 / 229.93 | 118.81 / 231.12 |
| Mapped 6/6 | 119.38 / 231.66 | 119.18 / 227.98 |

Mapped six-slot loaded echo rate mean 6966→7035 Hz.
Payload-only threshold 4/4 runs 5.063/5.124/5.125 Gbit/s,
6/6 5.116/5.117/5.108. Six-slot idle CPU 0.380→0.246 s,
voluntary switches 65117→10957. Direct/direct raw stock
~5.14 Gbit/s, so native reaches nearly the same rate.
No new physical cable throughput record.

Unrestricted priority comparison ran amid heavy and varying
concurrent rustc/Ghidra/build load, load average ~17 on 16
logical CPUs, CPU pressure some avg10 ~10%. Preserve all runs:

| Ordinary priority, loaded | Baseline Gbit/s | Threshold Gbit/s | Baseline CPU-s | Threshold CPU-s | Baseline voluntary switches | Threshold voluntary switches |
|---|---|---|---:|---:|---:|---:|
| Scalar | 4.114–5.025 | 4.223–4.910 | 1.523 | 1.722 | 119194 | 112272 |
| Mapped 4/4 | 4.582–5.021 | 4.032–4.896 | 0.896 | 0.836 | 127145 | 30847 |
| Mapped 6/6 | 4.124–5.017 | 3.998–4.617 | 0.897 | 0.878 | 124962 | 21103 |

Ordinary-priority metadata p99 mean (4/4) 733→1184 us,
(6/6) 754→1343 us, scalar 781→1234 us. Thus the uncontrolled
comparison shows fewer batch context switches but lower rates
and worse latency with the candidate; even unchanged scalar
controls vary strongly. Host contention confounds the results.
The matched-priority repeat shows restored bandwidth and
no material median metadata penalty. Do not claim ordinary
priority performance cannot regress under CPU contention.

36 instances, 216000 verified loaded metadata echoes,
72 GiB loaded plus 36 GiB payload-only, plus contract and
lifecycle payloads. Captures/summary.json and priority
captures/summary-priority.json on Asus under
rom-analysis/experiments/20261206-direct-native.

## Validation

Extended mapped-contract-test exercises RX wait for four slots
with 1/2/3 ready (must stay blocked), poll readiness at one,
threshold completion, partial-prefix signal interruption and
retry. TX test fills destination RX ring, commits eight pending
source slots and releases one peer slot at a time; ordinary poll
becomes writable at one while min_ready=4 waits for all four.
All four source/destination payload/metadata pairs passed.
Existing invalid command/mapping permissions, copyout fault,
backpressure, VMA lifetime, TX post-commit signal tests passed.
Both-end mapped unbind/reset, stale mapping isolation and fresh
zeroed rings passed; ordinary stream lifecycle, reset, full-ring
and vector faults passed. Post-reset native 1 GiB/dir mapped
5.114 Gbit/s, vector 5.045; exact odd tails; metadata-only
64 MiB/dir 1.732 Gbit/s. Short-tail throughput is not a robust
rate measurement. Module unloaded afterward.

Next: pair mapped data ownership with actual lookahead/remote
completion semantics, and obtain an independent physical xHCI
controller comparison for the remaining cable credit limit.

Final both direct 5000M, bMaxBurst0/0, ordinary bindings, module unloaded; temporary builds removed.
