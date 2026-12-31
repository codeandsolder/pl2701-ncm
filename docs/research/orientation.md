# JUC500 / PL2701 firmware and networking, 2026-12-29

For the latest physical tests see [Results](../../RESULTS.md). The recommendations below reflect the original investigation.

**Follow-up, 2026-12-30.** The [C firmware project](../../README.md) implemented this path. The earlier recommendation and inventory below describe the starting point. The physical V9b RAM build bound stock Linux CDC-NCM on both direct SuperSpeed ports with only the network function exposed. At MTU 1500, simultaneous TCP receiver goodput reached 4.64 Gbit/s combined versus a matched RNDIS median of 2.99 Gbit/s. A separate MTU 7500 run reached 4.80 Gbit/s. See [measurements and limitations](../../RESULTS.md). No NOR programming was performed. After repeated diagnostic reads, EP0 hung on both plugs. A USB reset then left the pair unable to enumerate. Cold unplug both ends together before further testing.

A separate standalone build using only C, the ROM ABI shim and mask-ROM entry points passed the Linux guest tests with the original 8 KiB patch removed. This is a simulator result. The [design](../../docs/design.md) and [fixture runbook](../../docs/bench.md) distinguish the RAM installer from that experiment.

The current 8051 builds use 2,240 bytes of code and constants in the V9b lab layout, or 3,039 bytes with standalone descriptors, USB 2 fallback and the mask ROM reset callback (SDCC 4.6.0). Both retain direct hardware forwarding. The default 15,360-byte NTB now has a limit of ten datagrams. This traded about 1% in short MTU 1500 measurements for substantially better behavior under deliberate Linux TX queue backpressure. In [two rounds of VM stress tests](../../RESULTS.md#repeat-after-the-reset-and-reopen-fixes) the ten-frame limit lost none of 73,728 test frames. The alternative 60 KiB / seven-frame profile for Linux jumbo tests lost none of 18,432. It requires both hosts to accept the larger transfer.

The emulator exposed separate failure cases around interrupted configuration transfers and rapid interface reopens. Firmware commit `090d8dc` has regression tests for these cases. No physical retest of that version yet. The diagnostic read timeout has not been reproduced under simulation.

**Initial recommendation.** Keep the ROM and hardware forwarding path. First test whether the primary bulk pair can carry CDC-NCM transfer blocks unchanged between two stock Linux drivers. A small open network implementation is a plausible project. Replacing the complete ROM is outside the demonstrated boot mechanism. The immediate opportunity is to bring ordinary TCP closer to the existing raw rate.

## What is actually here

Both ends of the same 0711:7500 cable were present at 5000 Mbit/s, direct ports `4-1` and `6-1`, PCI 04:00.3 and 04:00.4, both AMD 1022:1639. Both exposed the saved 251-byte configuration, RNDIS on interfaces 0/1, storage on 2, HID on 3/4, unbound vendor interface 5. Both Linux network interfaces were up. Port numbers differ from some earlier notes.

Read-only check through each port using the existing lab helpers with fixture and resident fingerprints, idle selector/latch, default overlay verification and a full CODE read of E000–FFFF. **Zero differing bytes on either side** against the V9b `lab-code.bin` suffix. This confirms running code, not today's NOR contents. No writes, resets, unbinding or new traffic benchmarks. “Stock” in later experiments generally means stock descriptors and partition on diagnostic firmware. The original factory patch differs.

Offline inventory rechecks the original NOR, two identical 64 KiB diagnostic captures, the reconstructed factory image, V9b and the Ghidra export. Run from this directory with `python3 firmware-inventory.py`. Add `--slots` for the ROM, factory and V9b jump targets as TSV.

| Visible CODE range | Size | What we can say |
|---|---:|---|
| 0000–BFFF | 48 KiB | Main ROM including reset, interrupts, USB, class handling, SPI and startup. 894 inferred functions, 33,143 summed body bytes. |
| C000–DFFF | 8 KiB | Separately linked window, apparently based at logical zero. Possibly boot or recovery code. Banking, full extent and purpose unresolved. Excluded from the function counts. |
| E000–FFFF | 8 KiB | Patch RAM. Factory reconstruction has 183 inferred functions including thunks, 6,125 summed body bytes. V9b changes 686 bytes from factory. |

Function sizes in the export are estimates. Tables, inline literals, indirect calls and missed code prevent treating the remainder as free space. Startup clears 6 KiB of XDATA, much of it already used. See [architecture](architecture.md) and disassembly.

* `../nor-16m.bin` contains the exact factory `live-8051-patch.bin` at offset 0x0200 through 0x21FF. The first MiB starting at 0x2800 equals `wormhole-lun.bin`. The WORMHOLE FAT volume has 32,671 sectors of 512 bytes and includes Wormhole.exe and Wormhole.app.
* BCB6 installs default jumps via B92B, then reaches A800. SPI branch 1CD1/A000 requests 0x2000 bytes from 0x0200 into E000. The marker checks are at A82D–A853. Keeping the 16-byte header, 80 three-byte jumps and four-byte trailer leaves **7,932 bytes maximum** for all code and data in a new patch. Existing initialization, USB fixes, descriptors and interrupt wrappers must be accounted for. A full replacement patch would still depend on ROM. Recovery from a broken but accepted patch is unproven.
* The original patch overrides 27 of 80 ROM targets. V9b redirects just two additional entries relative to factory, main-loop E02E and EP0 send E0CA. Its [working live loader][overlay] replaces only F200–F38F, 160 bytes for the descriptor hook and 240 for the experiment body. [Reduced descriptors][reduced] already worked on both ports. This is a useful prototype facility. A class implementation may require a new resident layout.

## Where the network handler fits

Static trace against the reconstructed factory image, with the relevant targets checked in V9b.

1. After boot, B7E3 calls E01F → 57FD → E034 → 9173. At 9173 and 917C the ROM passes R5 = 1 then 2, each time with R6:R7 = E040, to E064 → 5800. The split immediates explain why a search for a direct call to E040 misses this registration.
2. 5800 matches class records and installs callback pointers at internal RAM 39h + 2 × index (5915–5943). The main loop B7F8 calls E02E then E031 → 42F0. The latter uses E076 → FC71 and ROM B0E5. Follow the indirect calls at 2E28 → 39F0 and FC9A–FCAE.
3. **Slot 16 at E040** targets F651 in both factory and V9b. It handles events 04h/0Bh specially, uses the setup copy at XDATA 084C and calls the original ROM handler 3000 at F735. This is the first candidate for a network class replacement. Check calling convention, reset events, interface mapping and per-port state in emulation first. The live 400-byte region does not contain slot 16. A descriptor swap alone would leave the RNDIS handler in place.

## What the rates mean

[Prolific's brochure][pl] describes a 30–60 MHz 1T 8032 and hardware FIFO channels. At 5.324 Gbit/s aggregate the bridge moves about 666 MB/s, over 11 bytes per MCU clock even at 60 MHz. Keep packet bytes in hardware. [USB Gen 1 encoding][usb] reduces 5 Gbit/s per direction to 4 before packet and link overhead. **8 Gbit/s duplex is the post-encoding upper bound**, with less available to TCP.

Historical results in Gbit/s. Duplex is aggregate. Same-host here means both ends physically plugged into the Asus.

| Test | Result | Interpretation |
|---|---:|---|
| [RNDIS TCP](architecture.md), Asus and Wyse | 1.64 / 1.217 | Separate one-way runs, different hosts from later tests |
| [Asus and Wyse raw](performance.md) | 4.129 | Verified common interval, asymmetric |
| [Same-controller loopback][loop] | 5.022 | asyncbench-port.c, opposite side reported 5.019 |
| [Direct plus hub](20261205-envelope.md) | 4.67–4.68 | Modest coupling under opposite load |
| [Direct on separate AMD functions][topo] | 5.152 | Matched 64 KiB × 8 mean, original 4 KiB partition |
| [Best direct raw][topo] | **5.324** | Verified 1 GiB each way, 8 KiB per direction, 1 MiB × 3, RNDIS detached and its allocation repurposed |
| [Linux kernel transport](20261206-direct-native.md) | up to 5.125 | Mapped payload benchmark, no IP |
| [TUN + GSO](20261205-rawtun.md) | **4.94 TCP** | Best short same-host namespace test, split processes, MTU 1500, 128 KiB batches, zero flush delay. Mean loaded ping 7.42 ms. Custom framing and userspace required, no reconnect handshake. |

[Controlled RNDIS batching](20261205-packet-engine.md) raised one-way Ethernet frame rate from 1.429 to 2.114 with three frames per transfer. The 2.624 result used 128 frames beyond negotiated limits. These are synthetic frame tests. A fair stock TCP comparison on today's direct/direct setup is still needed.

[Finite drains][drain] with eight-packet IN bursts reached about 2.21 µs per KiB briefly. [Longer trains][refill] converged near 3 µs. Under continuous duplex, larger bursts introduced idle time and reduced aggregate to about 4.5 Gbit/s. Extra channels and removal of unused endpoints did not help. Host scheduling and bridge flow control remain plausible causes. No wire capture identifies the responsible side. For higher raw rates, compare different xHCI silicon with a two-host benchmark before more burst sweeps.

## First engineering experiment

* Establish matched TCP baselines in two isolated network namespaces to force traffic through the cable. Compare RNDIS, the existing tunnel and eventually NCM at MTU 1500. Track one-way and concurrent rates, loaded RTT, CPU, retransmits and exact payloads.
* Before changing firmware, use a host test harness to pass NCM transfer blocks (NTBs) through OUT08 → peer IN89 both ways. Start with NTB16, CRC off and a common 16 KiB limit as a test profile. Check short packets, explicit zero-length termination, 1024-byte multiples, back-to-back full blocks, queueing and asymmetric receive limits. A receive buffer must hold the peer's transmitted block. Test reset and one-sided reconnect. Earlier mixed-speed tests delivered 512-byte chunks as short packets on the SuperSpeed side, so mixed speed needs a separate solution.
* If framing works, implement descriptors, alternate settings, class requests, per-end MAC addresses, packet filters and carrier notifications linked to both ports' readiness. Verify two unmodified [Linux cdc_ncm drivers][linux] first. [Windows 11 includes UsbNcm.sys][win]. Validate Windows separately. Automatic addressing and discovery need their own tests beyond driver binding.
* Use Rust for the host harness, descriptor generation, state-machine tests and an 8051 emitter if useful. Local rustc 1.102.0-nightly has no MCS-51 target in `rustc --print target-list`, consistent with [Rust platform support][rust]. Budget hand-written 8051 or SDCC for device code until a Rust toolchain proves size and ABI compatibility. Keep generated open code independent of vendor binary blobs. A first FOSS release could be a patch generator consuming the owner's original image locally.

[overlay]: live-overlay-setup.md
[reduced]: 20261205-unused-endpoints.md
[loop]: burst.md
[topo]: topology-comparison.md
[drain]: drain-contention.md
[refill]: refill-window.md
[pl]: https://www.prolific.com.tw/wp-content/uploads/2025/05/PL2701-Product-Brochure-20141030.pdf
[usb]: https://fabiensanglard.net/usbcheat/usb3.2.pdf#page=79
[linux]: https://codebrowser.dev/linux/linux/drivers/net/usb/cdc_ncm.c.html
[win]: https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/supported-usb-classes
[rust]: https://doc.rust-lang.org/rustc/platform-support.html
