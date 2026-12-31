# PL2701 lab notebook

These are historical reports from the JUC500 experiments in December 2026. Start with the [hardware overview](orientation.md), then see the [current firmware design](../design.md) and [NCM measurements](../../RESULTS.md). Later measurements supersede early estimates.

The reports describe several generations of modified hardware and host software. References to scripts, captures and binaries describe the original lab setup. The archive excludes private device data, vendor images and separate driver projects. Treat the hardware procedures as experimental records. For the supported offline tests, follow the [build instructions](../../README.md#build-and-test-without-a-cable).

## What we learned

* The bridge forwarded a complete three-frame RNDIS transfer unchanged. That led us to try Ethernet aggregation with the stock NCM driver.
* The fastest verified raw test reached 5.324 Gbit/s combined. At that rate the bridge moves over 11 bytes per MCU clock at 60 MHz. Hardware forwards the payload while the 8051 handles control requests.
* Larger USB bursts drained a prefilled FIFO faster. Under sustained duplex traffic, refill delays ate up that advantage. The default firmware keeps the original burst setting.

## Reports

- [V5 burst investigation — 2026-12-05](20261205-burst.md)
- [Saturation envelope and full USB path audit — 2026-12-05](20261205-envelope.md)
- [First live V4 trace session — 2026-12-05](20261205-first.md)
- [Full burst and isochronous preparation — 2026-12-05](20261205-fullburst.md)
- [V6 live independent endpoint burst investigation — 2026-12-05](20261205-independent.md)
- [Independent kernel USB queues — 2026-12-05](20261205-kernel-queues.md)
- [Metadata latency geometry and multi-slot host transport, 2026-12-05](20261205-latency-geometry.md)
- [Local endpoint DMA investigation — 2026-12-05](20261205-local-dma.md)
- [Mapped coherent DMA rings — 2026-12-05](20261205-mapped-ring.md)
- [Matched endpoint configuration and duplex FIFO sweep](20261205-matched-burst.md)
- [One-way throughput and full-range burst experiment — 2026-12-05](20261205-oneway.md)
- [Packet engine, aggregation, and physical loopback — 2026-12-05 local](20261205-packet-engine.md)
- [Live V5 paired trace characterization — 2026-12-05](20261205-paired.md)
- [Host queue geometry and packet boundary experiments — 2026-12-05](20261205-queue-geometry.md)
- [Practical high-speed network tunnel — 2026-12-05](20261205-rawtun.md)
- [Timer calibration and topology checks — 2026-12-05](20261205-timing.md)
- [Unused endpoint overhead: live V9b — 2026-12-05](20261205-unused-endpoints.md)
- [Threshold-aware mapped-ring notifications](20261206-direct-native.md)
- [PL2701 ROM and transport characterization (2026-12-02)](architecture.md)
- [PL2701 burst laboratory — 2026-12-04](burst-setup.md)
- [Runtime burst sweep, 2026-12-05 local](burst.md)
- [Independent-controller benchmark — 2026-12-06](controller-comparison.md)
- [Local DMA mapping, timing and concurrent raw forwarding — 2026-12-05](dma-handoff.md)
- [Finite drain contention and idle residence — 2026-12-06](drain-contention.md)
- [Raw packet-engine timing, 2026-12-05](fast-register-trace.md)
- [Live FIFO laboratory findings — 2026-12-04](fifo-lab-live-results.md)
- [PL2701 FIFO lab — 2026-12-04](fifo-lab-setup.md)
- [Finite FIFO service, credit return and iterator I/O — 2026-12-05](finite-drain.md)
- [V7 full-range burst laboratory](fullburst-setup.md)
- [V6 independent endpoint burst controls — 2026-12-05](independent-setup.md)
- [V8 isochronous laboratory — 2026-12-05](iso-setup.md)
- [V9b resident overlay loader](live-overlay-setup.md)
- [JUC500 / PL2701 firmware and networking, 2026-12-29](orientation.md)
- [V5 paired register trace — 2026-12-05](paired-setup.md)
- [PL2701 throughput and FIFO characterization — 2026-12-03](performance.md)
- [V9 volatile descriptor-hook loader candidate](ram-loader-setup.md)
- [Previously exercised FIFO controls, direct/direct — 2026-12-06](refill-controls.md)
- [Replenishment-limited packet trains — 2026-12-06](refill-window.md)
- [Synchronized forwarding FIFO trace and isolated-packet controls — 2026-12-05](synchronized-trace.md)
- [Matched topology comparison — 2026-12-05](topology-comparison.md)
- [V4 bounded packet trace — 2026-12-05](trace-setup.md)
- [Confirmed PL2701 FIFO partition — 2026-12-04](v2-partition-results.md)

## Earlier work and identification

The November survey started with the [Prolific SDK](https://github.com/ProlificCom/PL2701_Libusb_SDK/tree/28e76552e7c42ac0bf2283c00a11b47eb0d25bf0). Its examples use bulk endpoints 08/89 and 0A/8B. On our JUC500 the vendor interface was number 5. Check the descriptors before assuming an interface number. [pl2701_pyusb](https://github.com/DidierA/pl2701_pyusb/tree/348bfbb7b84c4ef4441ebf1951fda8305f07d564) tested a related PL27A1. [barrier_usb_gate](https://github.com/JmirY/barrier_usb_gate/tree/356fcdb48e2975563f7ffadb203c3fc30a0ac933) uses a similar endpoint layout on an OTi device. The [USB 2 Wormhole investigation](https://github.com/rtk94/wormhole-switch-re/tree/b98ad22263bb33fe19e11f85f7db00d3a670ae05) covers a different storage-based transport.

The six patch files in the JUC500 1463.47 Windows update were identical 8 KiB images. Each contained 80 long jumps, many pointing outside the file. The [ROM investigation](architecture.md) explained where they go and confirmed the PL2701 identity from firmware strings. We did not inspect the die markings.
