# JUC500 measurements, 2026-12-29 to 30

The network-only code improved full-duplex TCP from **2.99 to 4.64 Gbit/s** at MTU 1500 on this cable. The best single jumbo-frame run was **4.80 Gbit/s**. The increase came with a real small-packet cost. A quiet IPv4 ping averaged about 2.7 ms with the default NCM timer and 0.11 ms on RNDIS.

## Method

Both plugs of one PL2701, SuperSpeed 5000M, direct root ports 4-1 and 6-1 on the two AMD 1022:1639 xHCI functions 04:00.3 and 04:00.4. Linux 7.3.1-1-cachyos, iperf 3.22, one stream per direction. Each interface had its own network namespace. The source and destination IP stacks could only communicate across the cable. This tests a single machine with two USB controllers. Results can change with different PCs, ports, drivers or hubs.

The reference is the RNDIS interface of the already installed V9b diagnostic image, with the original USB configuration and 4 KiB primary allocation. It is not a fresh factory flash. The network firmware ran in volatile patch RAM. No NOR programming was performed. Both variants used the kernel's own network driver. The custom TUN transport was not running.

- One warm-up second was omitted, then 4 to 6 measured seconds per trial. Runs with three directions rotated their order. Duplex is simultaneous receiver goodput in both directions. Each row in [trials.csv](results/trials.csv) is a timed trial. The report checks total received bytes divided by the common receive interval.
- The idle sample is 20 pings at 50 ms intervals before each series. Loaded ICMP ran at approximately 20 Hz. Interface counters and estimated host busy cores cover the entire run including warm-up. CPU use includes unrelated processes. Framing is the driver's aggregate transmit overhead divided by interface bytes plus overhead.
- [tools/bench.py](tools/bench.py) records local JSON lines, including per-second intervals. [tools/report.py](tools/report.py) regenerates the data table without host addresses. Old runs with no sysfs profile record have blank configuration columns. The forward and reverse columns divide each receiver's bytes by the same elapsed time as the total.

## Physical hardware

Medians in Gbit/s. A dash means that direction was not run separately.

| Series | MTU | Each direction tested | 4-1 → 6-1 | 6-1 → 4-1 | Duplex | Loaded mean RTT, duplex |
|---|---:|---|---:|---:|---:|---:|
| RNDIS reference | 1500 | 3 × 6 s | 1.645 | 1.662 | 2.987 | 2.76 ms |
| First NCM, 16384 / 40 / 4 | 1500 | 3 × 6 s | 2.312 | 2.314 | 4.396 | 3.19 ms |
| NCM, 15360 / 20 / 8 | 1500 | 2 × 6 s | 2.439 | 2.464 | 4.569 | 3.16 ms |
| NCM, 15360 / 12 / 8 | 1500 | 1 forward, 2 duplex × 5 s | 2.441 | — | **4.642** | 2.96 ms |
| NCM, 15360 / 10 / 8, EP0 hung | 1500 | 1 forward, 2 duplex × 5 s | 2.434 | — | 4.599 | 1.59 ms |
| NCM, 15360 / 20 / 8 | 3750 | 1 × 6 s | 2.488 | — | 4.747 | 2.64 ms |
| NCM, 15360 / 20 / 8 | 7500 | 1 × 6 s | 2.502 | — | **4.805** | 1.27 ms |

The three profile values are maximum NTB bytes, datagrams per block and primary FIFO KiB per direction. The best default-MTU pair measured 4.648 and 4.636 Gbit/s, an increase of 55.4% over the RNDIS median. Each of those two duplex runs had zero TCP retransmissions, zero interface drops and zero missed pings. Differences of a few hundredths of a Gbit/s need a longer crossover test. These are short trials, not a sustained ceiling.

### Default Linux settings

The first ten profiles used two 5 s duplex measurements around a 5 s forward test, plus a separate simultaneous IPv4 and IPv6 integrity check. All used MTU 1500. The comparison below orders results by measured duplex goodput.

| NTB bytes | Datagrams | KiB | Duplex Gbit/s | Forward Gbit/s |
|---:|---:|---:|---:|---:|
| 15360 | 12 | 8 | 4.642 | 2.441 |
| 15360 | 20 | 4 | 4.612 | 2.437 |
| 12288 | 14 | 8 | 4.592 | 2.407 |
| 15360 | 20 | 8 | 4.578 | 2.442 |
| 15360 | 40 | 8 | 4.567 | 2.427 |
| 9216 | 13 | 8 | 4.531 | 2.362 |
| 13824 | 20 | 8 | 4.524 | 2.413 |
| 15520 | 20 | 8 | 4.450 | 2.376 |
| 15464 | 16 | 8 | 4.440 | 2.382 |
| 16384 | 40 | 8 | 4.431 | 2.307 |

A subsequent 15360 / 10 / 8 run returned 4.599 duplex and 2.434 forward. EP0 was already unresponsive in this last case. The hardware forwarding path kept working. The median of the two duplex mean ping times was 1.59 ms, compared with 2.96 ms at 12 frames. With the control endpoint hung and just two samples, the latency difference needs a fresh test.

A 15 KiB block fits ten full-size frames and room for NCM bookkeeping, with much less zero padding than 16 KiB. Measured framing overhead fell from about 7.2% on the initial duplex profile to 2.5% with 12 datagrams. The small matched comparison at 20 datagrams gave no evidence of a benefit from a larger FIFO on its own. See [Linux cdc_ncm framing and padding](https://codebrowser.dev/linux/linux/drivers/net/usb/cdc_ncm.c.html).

The 12-frame runs averaged 10.35 and 10.43 Ethernet frames per transmitted block. In 85% and 81% of blocks the next frame did not fit. The frame count limit accounted for virtually all remaining flushes. Including the warm-up, driver TX bytes plus reported framing overhead imply about 4.97 and 4.99 Gbit/s of NCM traffic. These estimates use the complete iperf interval duration, so they include sampling skew at the counter boundaries. USB link-layer overhead is outside the counters. Earlier raw tests reached about 5.32 Gbit/s aggregate on these controllers with much larger transfers. The 10 Gbit/s sum of the two signaling rates is not an achievable TCP rate.

### Optional Linux settings

On the first image, disabling padding via `min_tx_pkt=65535` yielded 4.604 Gbit/s in one duplex run. The smaller NTB achieved similar throughput without changing host settings. Experiments with `tx_timer_usecs` also used the first 16 KiB image. Each setting had one 4 s duplex and one 4 s forward run.

| Timer µs | Idle mean ms | Duplex Gbit/s | Retransmits, both tests | Host TX drops, both tests |
|---:|---:|---:|---:|---:|
| 400 | 2.711 | 4.354 | 1 | 1 |
| 200 | 1.428 | 4.397 | 3 | 3 |
| 100 | 0.808 | 4.395 | 4 | 4 |
| 40 | 0.419 | 4.349 | 11 | 11 |
| 15 | 0.282 | 4.312 | 13 | 53 |
| 5 | 0.199 | 4.165 | 226 | 317 |
| 0 | 0.164 | 1.856 | 2 | 0 |

No permanent host tuning. Short timers need validation with the chosen smaller block size before recommending them.

### Correctness and recovery

- The raw transport passed 416 checked NTB16 blocks and 96 explicit zero-length terminators *in each direction* over the stock primary endpoints. That included consecutive full 16 KiB transfers.
- Simultaneous TCP payload comparison used independent IPv4 and IPv6 streams with sequence numbers and uneven writes. Both directions passed 512 MiB plus a tail on the first image, 256 MiB plus a tail on the second, and 128 MiB plus a tail at MTU 7500. Each of the ten profiles above passed 64 MiB plus a tail per direction. Full-MTU IPv4 and IPv6 pings were also checked.
- The compact profile's separate integrity run logged one host TX drop. A few other integrity runs also had TX drops. All received bytes matched. Across the 79 timed tests, the receivers counted 169,815,703,552 bytes and there were no reported RX drops, interface errors or missed loaded pings. TCP retransmissions and TX drops are preserved in the CSV. These results do not guarantee lossless UDP.
- First firmware missed a disconnect until the next reset. Polling both controller speed states fixed the one-sided test. Disabling 4-1 made the other end report no carrier, and traffic resumed after re-enumeration.
- A short vendor staging reply interrupted one restore. Both ports matched the same known intermediate image and recovery restored all 8,192 V9b bytes on each end. The host now verifies short scratch writes and never blindly repeats a commit.
- Under repeated, unpaced 8-byte lab reads, a later verification saw an inconsistent byte. Five independent complete reads then matched. After more switches both EP0s timed out. A 64 MiB plus tail test per direction and the 10-datagram benchmark still passed. Neither USB reset nor a logical disconnect recovered EP0. Both root hubs report no power switching. The MCU requires a physical cold disconnect. Pacing diagnostic requests is a mitigation awaiting a hardware retest. The cause remains open.

The physical benchmark reference is the local tag `bench-irq8`. Building with SDCC 4.6.0 #16555 reproduces the tested IHX byte for byte. It used two 8-byte speed packets. Results for the later single 16-byte notification design must be distinguished from these measurements.

## Simulation and driver tests

The standalone firmware ran with the captured mask ROM in uCsim. In an isolated QEMU guest both Linux 7.3.1-1-cachyos and 6.18.55-2-cachyos-lts bound the unmodified `cdc_ncm` driver on both simulated SuperSpeed ports. The guest exercised the real 8051 USB interrupt vectors, EP0 dispatch and C code. The bridge model checked the NTH16, NDP16, payload alignment, frame bounds and short packet termination on transfers in both directions. Each kernel passed automatic IPv6 link-local pings, speed and carrier checks, bidirectional TCP payload comparisons, UDP echoes through full MTU, configuration changes and reconnects at each end with stable MACs. Both kernels passed MTUs 1500, 7500, 7628 and 8178.

The ROM startup test used the first 512 bytes of the owner's saved board image. It verified all 82 SPI reads before the patch transfer, including both tables of 18 register settings, and the DMA request for 8 KiB from offset 0200 into E000. The per-cable seed computed from the backup matched the live serial. With those settings the maximum observed stack pointer was EDh including the aborted transfer test, starting at D4h. The test models the hardware's response to the SPI commands.

The standalone experiment also enumerated both ports at USB High Speed in a guest. Initially, the Linux 6.18 guest lost a UDP echo during simultaneous TCP traffic at MTU 8178. USB 2 now advertises a 1,514-byte Ethernet segment and Linux enforces MTU 1500. At this limit the guest passed simultaneous 8 MiB plus tail TCP comparisons, UDP echoes, IPv6 link-local and both reconnects. A mixed SuperSpeed and High Speed pair enumerated both interfaces with carrier down. These tests used no physical USB 2 hardware.

Withholding the first completion of the 94-byte USB 2 configuration used to leave the MCU in the ROM wait at 7FBE after 500,000 instructions. The peer's pending request went unanswered. The standalone firmware now bounds that wait. With either port interrupted, the simulated controller reports STALL for the abandoned request, supplies the peer's descriptor and accepts the next request.

On SuperSpeed, injecting a reset at the ROM send routine during a 112-byte descriptor request reproduced a similar wait in both the lab and standalone images. The 8- and 64-byte cases returned normally. The two builds now copy the configuration directly to the controller FIFO before the ROM completes it. Both reset cases on both images return to the main loop, answer the peer, clear the affected alternate setting and restore carrier after reconfiguration. This test injects a specific reset and timing. There is no evidence that either occurred during the diagnostic read failure.

Another test reopens the data interface by interrupting the ROM at 4544 just after it acknowledged alt 0. Previously the next poll saw both ports active and skipped the FIFO reset and notifications. With the new activation flag, both builds reset the FIFO and send speed and carrier again. Each port passed as the one that reopened.

The V9b 10-datagram build active at the time of the hardware failure and the new 16-byte interrupt build each passed an additional 131,072 simulated diagnostic reads. The test fired both USB interrupts together and ran the timer ISR during the test. Every returned byte matched CODE. No diagnostic read failure was reproduced. Real USB timing, DMA, controller state, power and physical resets remain outside the model. These results establish neither a fix for the physical timeout nor a sustained throughput figure. See [the design and test boundaries](docs/design.md).

With SDCC 4.2 and 4.6, the latest firmware also passed 92 cases in which the next 8- or 64-byte read arrived before the previous dispatch returned. On the same port, the test waited for the first completion command. On opposite ports, it injected the second USB interrupt at several points during the first handler. Replies, stack, event flags and loader state were checked after each pair.

An optional 60 KiB / 40-frame build passed the guest tests on both kernels. Both directions produced full 61,440-byte transfers after adjusting the driver TX limit. Individual LTS guest runs at jumbo MTU counted a host TX drop with both 60 KiB and 15 KiB / 12-frame firmware despite exact application payload comparisons. No guest speed is used as a physical measurement.

### Linux transmit queue stress test

The default changed to 10 frames because a small throughput tradeoff prevented drops during this test. Earlier physical 15 KiB profiles measured 4.599 Gbit/s with 10 frames and 4.642 Gbit/s with 12. The 10-frame profile hit its frame limit on over 99.99% of transmitted blocks during the two duplex runs. The 12-frame profile usually hit its byte limit first.

In a diskless guest we raised the sender's byte queue limits to 1 MiB and held USB bulk completions for 25 ms after enqueueing 512 numbered Ethernet frames of 1,514 bytes each. All trials reached 29 outstanding transfers. We then let the queue drain. Each cell below represents 12 bursts, or 6,144 frames, at the indicated Linux TX timer interval. Counts include drops while draining. See [individual trials](results/queues.csv).

| Guest kernel | Frame limit | Missing at 400 µs | Missing at 40 µs | Missing at 5 µs |
|---|---:|---:|---:|---:|
| 7.3.1 | 12 | 19 | 74 | 396 |
| 7.3.1 | 10 | 0 | 0 | 0 |
| 6.18.55 LTS | 12 | 22 | 93 | 477 |
| 6.18.55 LTS | 10 | 0 | 0 | 0 |

All missing sequence numbers matched the Linux sender's TX drop counts. At 400 µs with the 12-frame limit, frame 291 went missing in each burst. There were 29 queued transfers of 10 frames each. The driver counted one extra block before we resumed transfers. Guest function tracing showed the timer trying to transmit, taking and releasing a USB power reference and freeing a buffer without submitting the extra transfer. This matches the [NCM driver's retained frame and timer callback](https://codebrowser.dev/linux/linux/drivers/net/usb/cdc_ncm.c.html) and the [USB network driver's stopped-queue check](https://raw.githubusercontent.com/torvalds/linux/master/drivers/net/usb/usbnet.c).

This is a way to cause and avoid a specific Linux transmit drop. It does not show that every earlier drop on hardware had that cause. Jumbo frames, different kernels and memory pressure may still cause drops. Only one of the guest's two directions was stressed. No traffic left the VM.

To reproduce, run `TEST_KERNEL=installed-kernel-release make vm-test-queues`. Save `build/queue-12.log` and `build/queue-10.log` separately for each kernel. Run `python3 -B tools/report.py --queues --csv` with those four logs to regenerate the table. The precise counts depend on scheduling. The test checks numbered payloads and fails if the 10-frame profile loses a frame.

### Jumbo queue stress test

The 10-frame cap cannot prevent the byte limit being reached first with large datagrams. The 15 KiB build continued to show occasional TX drops in the guest at jumbo MTUs. For jumbo testing with Linux `--full-ntb`, a 60 KiB transfer can hold seven complete 8,192-byte Ethernet frames. Both guest kernels forwarded 57,422-byte NTBs in both directions with the seven-frame profile. There is no physical throughput measurement of this mode yet.

The same stress test at MTU 8178 used 128 frames per burst. Each condition offered 1,536 frames. Both hosts were configured for full-size transfers. The transmitter reached seven outstanding USB transfers. See [the jumbo data](results/queues-jumbo.csv).

| Guest kernel | Frame limit | Missing at 400 µs | Missing at 40 µs | Missing at 5 µs |
|---|---:|---:|---:|---:|
| 7.3.1 | 40 | 14 | 47 | 146 |
| 7.3.1 | 7 | 0 | 0 | 0 |
| 6.18.55 LTS | 40 | 22 | 83 | 175 |
| 6.18.55 LTS | 7 | 0 | 0 | 0 |

Use `make vm-test-queues-jumbo` and the same report command with `build/queue-40.log` and `build/queue-7.log` from each kernel. This is a stress case for Linux transmit queues. The 40-frame image remains useful at MTU 1500, where forty full-size frames fit.

### Repeat after the reset and reopen fixes

The [second set of 288 bursts](results/queues-repeat.csv) used firmware commit `090d8dc` and the same two Linux kernels, timers and frame sizes. The results below add the first and second sets. Each row represents 144 bursts under forced backpressure.

| MTU | NTB bytes | Frame limit | Offered frames | Missing frames |
|---:|---:|---:|---:|---:|
| 1500 | 15360 | 12 | 73,728 | 2,139 |
| 1500 | 15360 | 10 | 73,728 | 0 |
| 8178 | 61440 | 40 | 18,432 | 960 |
| 8178 | 61440 | 7 | 18,432 | 0 |

This repeat tests the firmware's advertised limits with Linux. It does not measure physical performance. Both the standard and jumbo profiles avoided the specific queue loss when paired with their intended MTU.

The clean build at `090d8dc` also passed 12 full guest runs, six configurations on each kernel. All five firmware builds and the standalone 8 KiB patch matched the local build byte for byte with SDCC 4.6. Running the standard 15 KiB firmware **outside** its intended MTU 1500 workload produced five host TX drops at MTU 8178 on Linux 6.18, spread over the lab and two standalone tests. TCP recovered every byte. The 60 KiB / seven-frame build had no TX drops in either full guest run.
