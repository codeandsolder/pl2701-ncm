# Local DMA mapping, timing and concurrent raw forwarding — 2026-12-05

## Confirmed hardware behavior
General sender ECBB (dispatch E0D0) uses FD53=05 for FC, FD53=01 for FE. Special B24F priming uses the reversed mapping; it is not the general IN sender. FD54 completion alone does not establish USB delivery. With the incorrect command, holding the route for another 4096 polls leaves endpoint count zero. The bit-3 variant also left count zero, but host postcondition failure prevented recording the actual USB result; bit-3 meaning is not established.

| Bank | Host path | Local XDATA | FD50 | FD43 | Route | FD53 |
|---|---|---|---|---|---|---|
| FC | hub 6-2.3 MSC IN85 | 1000 | 40 | 04 | FC91=04 | 05 |
| FE | direct 4-1 MSC IN85 | 1400 | 50 | 05 | FE99=04 | 01 |

General-hold delivered 512 bytes exactly; reference variant delivered 128 bytes matching an atomic source snapshot. FD54 ack, FD53 clear, then endpoint route clear follows ECBB. The reference/stream variants use bounded polls and restore saved registers; D4 denotes failed abort, not permission to restore a still-busy engine. FD50 may switch between 40 and 50 between host reads, so the harness permits only those two values while requiring other restored registers/idle states.

## Streaming and timer
The FC stream variant submits 1–64 full 1024-byte packets from XDATA1000 and waits for each endpoint to empty. Host preposts a full-size receive, compares the full source plus the atomic source prefix, and verifies repeated bytes. Eight trials (1/4/16/64 packets twice) all exact. Trigger-to-completion bandwidth at 64 packets: 78.814–82.236 Mbit/s.

| Length (bytes) | DMA polls | Endpoint drain polls |
|---:|---:|---:|
| 64 | 22 | 10–11 |
| 128 | 44 | 10–12 |
| 256 | 86 | 11–13 |
| 512 | 172 | 13–15 |
| 1024 | 342 | 17–18 |

Length sweep: four live trials per smaller size, 53 full-size packets. DMA poll count scales nearly linearly. Timer variant captures Timer0 high-low-high before start and after completion, correcting rollover; no timer writes. Earlier effective calibration 4.979793 MHz includes ISR/reload overhead, so time conversions are approximate. Idle full-size timer measurements: 53 packets, 432–433 ticks, median 433 (~86.95 us, ~94.2 Mbit/s). Median inter-operation gap 37 ticks (~7.43 us); p95 39, max 45. Measured phase includes firmware overhead. This is not a measurement of an intrinsic DMA silicon limit or maximum USB-controller throughput.

Both banks: eight independent 512-byte live trials each, exact payload and atomic prefix; FC and FE each 219–220 ticks (~44 us). FE source limited to 1400..15ff, avoiding scratch at 1600+.

## Concurrent forwarding
Same overlay with MSC detached: baseline raw duplex 512 MiB/dir, 4.693 Gbit/s. Loaded raw duplex 2 GiB/dir, 4.652 Gbit/s, verified alongside 64 local DMA commands x 16 packets = 1024 KiB local IN traffic, no mismatches. All 64 command windows lie inside the raw common RX interval (7.250466 s); cumulative window time 0.15802 s. DMA-phase ticks 432–434, median and p95 433; inter-operation gap min 37, median 192 (~38.56 us), p95 353, max 560. No measurable DMA-phase slowdown. Gap increase is consistent with shared USB scheduling, but not proof of the precise arbitration or credit mechanism. Active-window raw A/B 2.150/2.392 Gbit/s vs outside 2.28589/2.368905; per-direction window quantization bound 0.2123 Gbit/s prevents strong conclusions about instantaneous raw throughput. See load-summary.json and timestamp logs.

## Raw local injection attempt
One 128-byte FC raw IN89 trial with FC81 bit2, inferred FD43=02, general FD53=05. Both raw interfaces claimed and idle, peer/full guards. DMA itself reached bounded timeout D2 (2048 polls); USB delivered zero bytes, endpoint idle, saved route/count restored. Default overlay and MSC binding restored without a reconnect. Raw endpoint DMA route remains unverified; this does not prove injection impossible. No blind selector sweep.

## Validation and state
14 variants, 692 mocked Ghidra checks (not a USB hardware emulator): 4 handoff variants x40, stream x52, 5 trace variants x52, timer x52, two bank timer variants x52, raw x64. Logs, code images, exact overlay bytes, manifests, generator/runner and recovery sources retained here. The earlier postcondition check masked the actual USB outcome of arm-hold; corrected harness independently reports completion. A USB reset occurred around earlier arm/restore work, causation uncertain; recovered remotely. Shared sccache briefly unavailable then recovered; all host compilation used sccache.
Final regression: exact original 400-byte active overlays verified on both ends, 5000M links, usb-storage on both; 512 MiB per direction byte-verified, 4.557/4.641/4.522 Gbit/s. Slightly lower than best baseline, no claim of improved raw line rate. No NOR writes. No further manual reconnect required.
Next: retain hardware forwarding; characterize physical transaction scheduling, credit return, and packet-engine occupancy using reliable observables. Local DMA is useful for independent traffic generation, not a high-throughput forwarding replacement. Do not repeat unsupported raw injection or burst sweeps without new evidence.
