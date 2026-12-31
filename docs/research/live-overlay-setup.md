# V9b resident overlay loader

Programmed and verified 2026-12-05, but V8 remains active until both ends
are disconnected from power simultaneously. Do not flash again.
Full NOR SHA256 e49b02b2932ccac1f0ec25acfcbac3737e5d1c7d929c2aab9d9d61fc34c092b6.
Both 4 KiB sectors read back exactly. V8 preimage and prior blocks retained.
USBDEVFS_RESET was tested and does not reload MCU code from NOR.

Resident guard/commit EFFE–F07F and dispatch/helpers F390–F3FF.
Mutable F200–F38F (400 bytes): descriptor hook 160 bytes, experiment
body 240 bytes. Stage XDATA1600–178F. Selector 17F0: 50 stage, 51
commit, 52 success, 53 failed. Internal latch 17F2 disables the overlay
after failure; not host-writable. Interrupts disabled during copy and
MOVC verification; PCON restored. Default overlay retains full burst
bulk controls and all eleven V5 trace modes.

6178 Ghidra emulator checks passed (4096 descriptor, 18 boundary,
2040 dispatch/bank/latch, 24 copy/verify). PCON's actual instruction
RAM mapping is not modeled. No claim of live update success before
hardware verification.

## Activation and first hardware test

Asus fixture: direct 4-1, hub 6-2.3. Re-read busnum/devnum from sysfs,
do not assume addresses after cold boot. Both ends must be at 5000.
Use root for USB operations. Custom module unloaded.
Compile host tools with cc -std=c17 -Wall -Wextra -Werror -O2 and
pkg-config --cflags --libs libusb-1.0; binaries are not retained.

1. Cold-disconnect both cable ends simultaneously, then reconnect.
2. overlay-load BUS ADDRESS verify overlay.bin
3. overlay-load BUS ADDRESS probe overlay.bin
   The probe modifies only padding offsets 159 and 399, verifies all
   400 CODE bytes, then restores and verifies original overlay.
4. Verify original bulk traffic. If any verification fails, stop and
   inspect selector/latch/CODE; never clear a failed commit blindly.
5. Apply only reviewed experiment overlays using exact old/new files.
   Return to overlay.bin and verify before changing experiments.

## Clock experiment

experiments/clock/clock-overlay.bin, 123-byte main-loop body.
2040 emulation cases pass. C1 command, D1 completion, snapshot at
XDATA1600. Timer0 and software rollover snapshot, no MMIO writes.
Apply using overlay-load BUS ADDRESS apply overlay.bin
experiments/clock/clock-overlay.bin (one command line).
From experiments/clock:
clock-sample BUS ADDRESS clock-overlay.bin 64 250 > clock.csv
uv run --no-project python analyze-clock.py clock.csv
Read the script's CLI before invocation. Samples are bracketed by host
monotonic timestamps. The fitted effective timer increment rate includes
ISR/reload latency; it is not an exact free-running oscillator measurement.
Restore stock overlay. Synthetic wrap test passed, live test pending.

## Atomic local DMA experiment

experiments/dma-source/dma-overlay.bin, 236-byte body; 40 emulator checks
pass (mocked MMIO). One stock-ROM B24F-like transfer from local XDATA1000
to hub-side MSC IN85. No arbitrary raw endpoint route. Checks idle DMA,
stock FC91/92/97; saves FD43 and FD50..52, starts FD53=1, bounded 2048
polls, acknowledges completion, restores registers. C1 command; D1
completed; D2 timeout; D3 precondition rejected; D4 failed cleanup.
8-byte result record at 1600 (D1/D2/D4). D3 produces no record.

Only after successful padding and clock probes, with no active I/O:
check both MSC devices unmounted and unused, explicitly unbind MSC
interface 2 on both ends. Leave unrelated devices untouched.
Apply DMA overlay. Run dma-sample on exact hub-side 6-2.3 BUS ADDRESS
with dma-overlay.bin. It verifies resident and overlay fingerprint,
FC90=05, endpoint/engine idle, nonzero 512-byte source, preposts bulk
IN85, sends C1, checks restored registers and exact returned bytes.
No automatic detach, no flash writes, no retry. If D4 or unknown state,
stop and inspect, do not restore by guessing. If clean, restore original
overlay, rebind MSC and run bulk regression. This historical B24F-like command is not the general IN sender.
See experiments/dma-handoff/RESULTS.md for verified ECBB mapping.

## Reset investigation

A800 calls 1CD1 to prepare SPI boot copy arguments then A000, a
NOR-to-code DMA path. R2:R3=2000, R4:R5=0200, R6:R7=E000.
A000 configures FD60–6C, starts FD62=09 and waits for bit 1.
BE86 enables EA and uses timeout counters IRAM67/68, serviced by
Timer0 ISR 9CDE. 9BD5 is the SD-card branch. This is a reload path,
not a verified MCU reset. Live use would overwrite currently executing
patch/jump tables with interrupts enabled. Do not invoke it in place.
No genuine reset/watchdog register established.

## Live activation — 2026-12-05

V9b physically active after user cold reconnect. Exact 400-byte default
verified; padding probe on both pages passed. Multiple raw-only, clock,
and DMA overlay updates/restorations verified, no NOR writes or manual
reconnect. Both ports can reenumerate independently via targeted
SS/HS companion port disable/enable; see experiments/raw-only/cycle-port.sh.
Clock 64/64 valid, effective rate4.979793MHz. DMA D1/FD54=01 but USB IN85
timed out zero bytes, registers restored, EP0 healthy; normal driver
binding restored. Final settled bulk4.617–4.684 Gbit/s. See
rom-analysis/experiments/20261205-unused-endpoints/RESULTS.md.

## Current DMA results — 2026-12-05

General local MSC IN DMA works on both banks (FC FD53=05, FE=01).
Serial full-size packets take ~87 us for the DMA phase, unchanged under
saturated raw duplex traffic; endpoint drain/loop gap grows under load.
Raw IN89 with inferred selector 02 timed out cleanly; not a verified route.
The stock overlay and both MSC bindings are restored. Final raw duplex
regression 4.522–4.641 Gbit/s. No raw throughput improvement established.
Detailed measurements and reproducibility: [DMA handoff results](dma-handoff.md).

### Raw packet-engine timing (2026-12-05)

[Detailed results](fast-register-trace.md): read-only fast and event overlays establish ~500 MB/s active serialization, with FC/FE count-high descending during transmission. State03 packet periods track measured throughput within 1%. Hub-IN burst8 creates clustered short packet intervals and raises forward unidirectional throughput from 2.398 to 2.694 Gbit/s, but shifts duplex bandwidth rather than increasing aggregate (4.668 vs 4.638 Gbit/s). Stock descriptors and exact default overlays restored in final completed campaign; separate final regression unavailable. No NOR changes.

### Synchronized count register semantics (2026-12-05)

[Detailed synchronized trace and isolated-packet controls](synchronized-trace.md): FC86/87 and FE46/47 mirror the remaining forward FIFO count; FE86/87 and FC46/47 mirror reverse. Both stay full while accepted source packet waits for destination receive. IN counters on the two directional FIFOs drain concurrently, but four-count overlap does not establish four physical wire activities. Do not claim cut-through. Hub-IN burst8 increases phase correlation and shifts capacity; no aggregate improvement. New topology-independent bank discovery and baseline runner; restored stock duplex 4.687–4.688 Gbit/s.

### Finite FIFO timing and iterator I/O (2026-12-05)

[Detailed results](finite-drain.md): prefilled hub FIFO with IN8 drains at 2.242 us/packet (~3.65 Gbit/s equivalent); stock 3.389 us. Four 1KiB TDs add substantial gaps. Guarded fill and one-vacancy refill establish 2.811/3.213 us same-TD refill versus 4.217/4.418 us separate TD. Host iterator I/O results show 64x1KiB vectors improve duplex 2.612–2.619→4.687 Gbit/s, scalar ceiling unchanged. Both exact original overlays and stock descriptors restored, module unloaded; final raw duplex 4.552–4.610 Gbit/s.

2026-12-06: direct/direct packet-service isolation, symmetric burst,
independent TX/RX TD geometry, and logical endpoint renumbering tested.
Best remains 5.324Gbit/s raw with 8KiB forwarding FIFOs and 1MiB TDs.
Stock 8KiB FIFO almost never empty; output packet cadence ~3.1us,
despite ~2.21us admission into available FIFO space. IN burst8 adds
starvation, independent of partition or TD geometry. IN89->IN82
works but produces no improvement. See experiments/topology-comparison/
RESULTS.md and renumber.log, and fast-register-trace capture-direct-*.
Exact stock configuration restored; no NOR changes.

2026-12-06: experiments/drain-contention/RESULTS.md — finite 8KiB
drain IN8 and matched IN/OUT8 median2.209us even under reverse load,
stock3.012us. Matched bursts still ~4.51Gbit/s aggregate. New V18
idle-bit-only full-timer tracer establishes 13.0–13.5% IN8 duplex
idle vs0–0.027% stock; approximate 85% of throughput regression
explained by idle residence. V17 full count transition tracer
aliases intermediate states; do not use for dwell reconstruction.
Best record still5.324Gbit/s. Nvidia xHCI available on Asus PCI01:00.2
but external port routing unconfirmed. Both exact stock overlays,
FD31=04, original descriptors and ordinary driver bindings restored.

2026-12-06: experiments/refill-window/RESULTS.md — 4096 controlled
full-flag recovery trials, 2048 8KiB finite packet trains and 1024
capacity trials establish refill-limited cadence. IN8 starts ~2.2us,
converges ~3us by32–64 packets; 8KiB recovery ~24us regardless of
stock/IN8/matched8. Cross raw/RNDIS physical FIFO paths no improvement;
both paths saturated stock~3.74Gbit/s. Best continuous5.324 unchanged.
Restored original overlay/partition/descriptors and normal drivers,
final stock5.148. Next alternate xHCI or physical transaction trace.

2026-12-06: experiments/refill-controls/RESULTS.md — FD34/37/38
01->02 no gain stock or IN8, FD35 20->40 no stock gain; FD36
20->40 interrupted long transfer, observed FD31 reset4 and
FD36=40, recovered exact stock control image and reset synthetic
FIFO, no flash. Independent two-host benchmark with topology/clock/byte verification and tests.
See experiments/controller-comparison/RESULTS.md and repo
research/PL2701-CONTROLLER-COMPARISON.md. Same AMD controller
type on both physical ends; no new sustained record above5.324.
