# JUC500 measurements, 29–31 December 2026

At MTU 1500 an earlier 15 KiB NCM build raised one-way TCP from **1.65 to 2.44 Gbit/s** forward and from **1.66 to 2.46 Gbit/s** in reverse on the cable. The current build sustained **2.31 Gbit/s each way at once** for a minute. Idle ping averaged 2.7 ms with the Linux NCM defaults and 0.11 ms with RNDIS.

The [cable measurements](#physical-hardware) include [one-way traffic at three MTUs](#one-way-and-jumbo-traffic-on-the-cable). The [Linux guest comparisons](#latency-and-mixed-traffic-in-linux-guests) test ways to reduce that delay, including [interactive replies during a transfer](#application-response-during-a-transfer) and [socket buffers for competing flows](#tcp-buffers-on-a-busy-link). These last two experiments still need a paired cable run.

## Method

Both plugs of one PL2701, SuperSpeed 5000M, direct root ports 4-1 and 6-1 on the two AMD 1022:1639 xHCI functions 04:00.3 and 04:00.4. Linux 7.3.1-1-cachyos, iperf 3.22, one stream per direction. Each interface had its own network namespace. The source and destination IP stacks could only communicate across the cable. This tests a single machine with two USB controllers. Results can change with different PCs, ports, drivers or hubs.

The reference is the RNDIS interface of the already installed V9b diagnostic image, with the original USB configuration and 4 KiB primary allocation. It is not a fresh factory flash. The network firmware ran in volatile patch RAM. No NOR programming was performed. Both variants used the kernel's own network driver. The custom TUN transport was not running.

- One warm-up second was omitted. The original trials measured 4 to 6 seconds each, and the current build was measured for 60 seconds. Runs with three directions rotated their order. Duplex is simultaneous receiver goodput in both directions. Each row in [trials.csv](results/trials.csv) is a timed trial. The report checks total received bytes divided by the common receive interval.
- The idle sample is 20 pings at 50 ms intervals before each series. Loaded ICMP ran at approximately 20 Hz. Interface counters and estimated host busy cores cover the entire run including warm-up. CPU use includes unrelated processes. Framing is the driver's aggregate transmit overhead divided by interface bytes plus overhead.
- [tools/bench.py](tools/bench.py) records local JSON lines, including per-second intervals. [tools/report.py](tools/report.py) regenerates the data table without host addresses. Old runs with no sysfs profile record have blank configuration columns. The forward and reverse columns divide each receiver's bytes by the same elapsed time as the total.

## Physical hardware

Medians in Gbit/s. A dash means that direction was not run separately.

| Series | MTU | Each direction tested | 4-1 → 6-1 | 6-1 → 4-1 | Duplex | Loaded mean RTT, duplex |
|---|---:|---|---:|---:|---:|---:|
| RNDIS reference | 1500 | 3 × 6 s | 1.645 | 1.662 | 2.987 | 2.76 ms |
| RNDIS repeat, 30 December | 1500 | 2 × 6 s | 1.644 | 1.661 | 3.013 | 2.93 ms |
| First NCM, 16384 / 40 / 4 | 1500 | 3 × 6 s | 2.312 | 2.314 | 4.396 | 3.19 ms |
| NCM, 15360 / 20 / 8 | 1500 | 2 × 6 s | 2.439 | 2.464 | 4.569 | 3.16 ms |
| NCM, 15360 / 12 / 8 | 1500 | 1 forward, 2 duplex × 5 s | 2.441 | — | **4.642** | 2.96 ms |
| NCM, 15360 / 10 / 8, EP0 hung | 1500 | 1 forward, 2 duplex × 5 s | 2.434 | — | 4.599 | 1.59 ms |
| NCM, 15360 / 20 / 8 | 3750 | 1 × 6 s | 2.488 | — | 4.747 | 2.64 ms |
| NCM, 15360 / 20 / 8 | 7500 | 1 × 6 s | 2.502 | — | **4.805** | 1.27 ms |

The three profile values are maximum NTB bytes, datagrams per block and primary FIFO KiB per direction. The best default-MTU pair measured 4.648 and 4.636 Gbit/s, an increase of 55.4% over the RNDIS median. Each of those two duplex runs had zero TCP retransmissions, zero interface drops and zero missed pings. Differences of a few hundredths of a Gbit/s need a longer crossover test.

### Current RAM build

The 15 KiB / 10-frame build with the single 16-byte speed notification sustained **4.612 Gbit/s for 60 seconds** at MTU 1500, with 2.311 Gbit/s from `4-1` to `6-1` and 2.302 Gbit/s in the other direction. It had zero TCP retransmissions, zero interface drops or errors, and one missed ping under load. Both ends reached each other over IPv6 link-local. The cable also passed simultaneous TCP payload comparisons of 512 MiB plus a tail per direction and IPv4 and IPv6 UDP echoes through full MTU.

The client also recorded 60 one-second intervals after warm-up. Its send rate ranged from 2.248 to 2.339 Gbit/s and its receive rate from 2.258 to 2.336 Gbit/s. The full-run rates above use the receiver at each end.

Both ends verified the full RAM patch after staging. On the first enumeration, `6-1` returned STALL when Linux selected the active data interface. A single manual `cdc_ncm` bind retried the same request successfully. Both later one-sided reconnects restored the original MAC and traffic without a manual bind. The rollback restored and verified all 8,192 V9b bytes on each end, and Linux rebound `rndis_host` on both.

In the later RNDIS repeat all six runs had zero TCP retransmissions, interface drops, errors and missed pings. Idle mean RTT was 0.115 ms. During the next pre-installation read, `4-1` returned inconsistent CODE, then timed out reading EE88. Both ports then timed out on a standard GET_CONFIGURATION. The installer had yet to write any RAM. This occurrence narrows the failure to a condition that can arise while V9b alone is running. It still requires a cold disconnect.

Earlier USB traces showed requests to the shared MCU just 52 µs apart when switching plugs. During a separate recovery timeout the gap before the failed read was 584 µs. The loader now enforces a shared gap across plugs and waits 1 ms after each eight-byte CODE read. The simulated timing test covers both plug changes and timeouts. We have no physical evidence yet that the longer gap prevents the hang.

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

### One-way and jumbo traffic on the cable

These are paired six-second trials of the earlier 15 KiB / 20-frame image. Each MTU had one forward run and one duplex run. The delay columns show the 95th percentile of pings during that run.

| MTU | Forward Gbit/s | Forward p95 ms | Duplex Gbit/s | Duplex p95 ms | TX drops, both tests |
|---:|---:|---:|---:|---:|---:|
| 1500 | 2.424 | 2.24 | 4.573 | 3.61 | 0 |
| 3750 | 2.488 | 1.88 | 4.747 | 3.05 | 1 |
| 7500 | 2.502 | 1.59 | 4.805 | 1.67 | 0 |

Moving from MTU 1500 to 7500 gained 3.2% forward and 5.1% duplex. Loaded p95 fell by 0.65 ms forward and 1.94 ms duplex. This is the reason to try MTU 7500 with the [two-frame limit](#two-frames-per-15-kib-transfer-at-mtu-7500). That limit also changes how Linux groups small acknowledgments. It needs a separate physical measurement.

#### What each end sends

The separate Linux transmit counters in [trials.csv](results/trials.csv) include the warm-up and concurrent pings. In those same six-second `rev2-mtu-*` tests the firmware allowed up to 20 Ethernet frames in a USB transfer. The return frames averaged 66 bytes during the one-way tests, consistent with TCP acknowledgments. Each entry below gives frames per USB transfer.

| MTU | One-way data | Return traffic | Duplex, 4-1 | Duplex, 6-1 |
|---:|---:|---:|---:|---:|
| 1500 | 10.00 | 19.95 | 10.79 | 10.79 |
| 3750 | 4.00 | 19.99 | 5.47 | 5.38 |
| 7500 | 2.00 | 19.96 | 2.97 | 2.97 |

At MTU 7500 the data sender used 147,036 transfers and the other host used 7,359. A two-frame cap would also apply to that return traffic. The Linux hosts can change how often they acknowledge data, so these counts alone cannot predict throughput with the smaller cap.

### Optional Linux settings

On the first 16 KiB image, suppressing padding with `min_tx_pkt=65535` yielded 2.433 Gbit/s forward and 4.604 Gbit/s duplex. Against the 400 µs row below, forward framing overhead fell from 7.61% to 1.40% while forward ping p95 rose from 2.10 to 2.59 ms. The smaller 15 KiB build reached similar rates with the Linux defaults. Each setting below used one 4 s duplex and one 4 s forward run on the 16 KiB image.

| Timer µs | Idle mean ms | Forward Gbit/s | Forward p95 ms | Duplex Gbit/s | Duplex p95 ms | Retransmits, both tests | Host TX drops, both tests |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 400 | 2.711 | 2.311 | 2.10 | 4.354 | 7.43 | 1 | 1 |
| 200 | 1.428 | 2.307 | 2.18 | 4.397 | 3.74 | 3 | 3 |
| 100 | 0.808 | 2.194 | 3.31 | 4.395 | 3.69 | 4 | 4 |
| 40 | 0.419 | 2.299 | 1.59 | 4.349 | 2.88 | 11 | 11 |
| 15 | 0.282 | 2.298 | 1.37 | 4.312 | 2.74 | 13 | 53 |
| 5 | 0.199 | 2.292 | 1.24 | 4.165 | 2.43 | 226 | 317 |
| 0 | 0.164 | 1.529 | 0.61 | 1.856 | 2.65 | 2 | 0 |

At 40 µs the forward test had zero drops and retransmissions. All eleven drops and retransmissions came from the duplex run. In the forward test, cutting the timer from 400 to 40 µs reduced the mean number of frames per transfer from 10.00 to 9.31 on the data sender and from 27.85 to 4.24 on the return path. Disabling batching altogether cost 34% of the forward rate and 57% of the duplex rate. Those tradeoffs motivated the load-dependent timer. The new firmware and that timer still need a paired cable test.

### Correctness and recovery

- The raw transport passed 416 checked NTB16 blocks and 96 explicit zero-length terminators *in each direction* over the stock primary endpoints. That included consecutive full 16 KiB transfers.
- Simultaneous TCP payload comparison used independent IPv4 and IPv6 streams with sequence numbers and uneven writes. Both directions passed 512 MiB plus a tail on the first image, 256 MiB plus a tail on the second, and 128 MiB plus a tail at MTU 7500. Each of the ten profiles above passed 64 MiB plus a tail per direction. Full-MTU IPv4 and IPv6 pings were also checked.
- The compact profile's separate integrity run logged one host TX drop. A few other integrity runs also had TX drops. All received bytes matched. Across the original 79 timed tests, the receivers counted 169,815,703,552 bytes and there were no reported RX drops, interface errors or missed loaded pings. TCP retransmissions and TX drops are preserved in the CSV. These results do not guarantee lossless UDP.
- First firmware missed a disconnect until the next reset. Polling both controller speed states fixed the one-sided test. Disabling 4-1 made the other end report no carrier, and traffic resumed after re-enumeration.
- A short vendor staging reply interrupted one restore. Both ports matched the same known intermediate image and recovery restored all 8,192 V9b bytes on each end. The host now verifies short scratch writes and never blindly repeats a commit.
- Under repeated, unpaced 8-byte lab reads, a later verification saw an inconsistent byte. Five independent complete reads then matched. After more switches both EP0s timed out. A 64 MiB plus tail test per direction and the 10-datagram benchmark still passed. The MCU recovered after physically disconnecting both ends. In a later attempt, USB tracing captured a stall during a scratch write and a separate timeout during V9b readback. The loader now verifies scratch after a stalled write and skips a duplicate full read when recovery has already verified that the original code is still in place. These changes do not establish the cause of the timeout.

The earlier short NCM benchmarks used the two-packet speed notification design. The local tag `bench-irq8` builds the tested reference IHX byte for byte with SDCC 4.6.0 #16555.

## Simulation and driver tests

The standalone firmware ran with the captured mask ROM in uCsim. In an isolated QEMU guest both Linux 7.3.1-1-cachyos and 6.18.55-2-cachyos-lts bound the unmodified `cdc_ncm` driver on both simulated SuperSpeed ports. The guest exercised the real 8051 USB interrupt vectors, EP0 dispatch and C code. The bridge model checked the NTH16, NDP16, payload alignment, frame bounds and short packet termination on transfers in both directions. Each kernel passed automatic IPv6 link-local pings, speed and carrier checks, bidirectional TCP payload comparisons, UDP echoes through full MTU, configuration changes and reconnects at each end with stable MACs. Both kernels passed MTUs 1500, 7500, 7628 and 8178.

The ROM startup test used the first 512 bytes of the owner's saved board image. It verified all 82 SPI reads before the patch transfer, including both tables of 18 register settings, and the DMA request for 8 KiB from offset 0200 into E000. The per-cable seed computed from the backup matched the live serial. With those settings the maximum observed stack pointer was EDh including the aborted transfer test, starting at D4h. The test models the hardware's response to the SPI commands.

The standalone experiment also enumerated both ports at USB High Speed in a guest. Initially, the Linux 6.18 guest lost a UDP echo during simultaneous TCP traffic at MTU 8178. USB 2 now advertises a 1,514-byte Ethernet segment and Linux enforces MTU 1500. At this limit the guest passed simultaneous 8 MiB plus tail TCP comparisons, UDP echoes, IPv6 link-local and both reconnects. A mixed SuperSpeed and High Speed pair enumerated both interfaces with carrier down. These tests used no physical USB 2 hardware.

Withholding the first completion of the 94-byte USB 2 configuration used to leave the MCU in the ROM wait at 7FBE after 500,000 instructions. The peer's pending request went unanswered. The standalone firmware now bounds that wait. With either port interrupted, the simulated controller reports STALL for the abandoned request, supplies the peer's descriptor and accepts the next request.

On SuperSpeed, injecting a reset at the ROM send routine during a 112-byte descriptor request reproduced a similar wait in both the lab and standalone images. The 8- and 64-byte cases returned normally. The two builds now copy the configuration directly to the controller FIFO before the ROM completes it. Both reset cases on both images return to the main loop, answer the peer, clear the affected alternate setting and restore carrier after reconfiguration. This test injects a specific reset and timing. There is no evidence that either occurred during the diagnostic read failure.

Another test reopens the data interface by interrupting the ROM at 4544 just after it acknowledged alt 0. Previously the next poll saw both ports active and skipped the FIFO reset and notifications. With the new activation flag, both builds reset the FIFO and send speed and carrier again. Each port passed as the one that reopened.

The V9b 10-datagram build active at the time of the hardware failure and the new 16-byte interrupt build each passed an additional 131,072 simulated diagnostic reads. The test fired both USB interrupts together and ran the timer ISR during the test. Every returned byte matched CODE. No diagnostic read failure was reproduced. Real USB timing, DMA, controller state, power and physical resets remain outside the model. These results establish neither a fix for the physical timeout nor a sustained throughput figure. See [the design and test boundaries](docs/design.md).

With SDCC 4.2 and 4.6, the latest firmware also passed 92 cases in which the next 8- or 64-byte read arrived before the previous dispatch returned. On the same port, the test waited for the first completion command. On opposite ports, it injected the second USB interrupt at several points during the first handler. Replies, stack, event flags and loader state were checked after each pair.

`make rom-sim-profiles` also exercised the current standard, one-frame, two-frame, four-frame and both 60 KiB images in RAM and at startup, then the standalone image at startup. All 6,428 scenarios and 290,997 byte and register checks passed using the saved ROM and synthetic board settings.

Separately, the host loader model tested all 30 ordered pairs of those six RAM profiles. It completed 480 switches, including 210 with one scratch byte changed before staging. Both simulated ports matched the requested image after every switch and the original image after all 30 rollbacks. Repeated switches needed one or three data writes and 24 extra reads in place of rewriting 187 scratch bytes. The loader still verified the whole staging buffer before each commit. This test modeled memory and commands, so it could not reproduce a USB timeout.

An optional 60 KiB / 40-frame build passed the guest tests on both kernels. Both directions produced full 61,440-byte transfers after adjusting the driver TX limit. Individual LTS guest runs at jumbo MTU counted a host TX drop with both 60 KiB and 15 KiB / 12-frame firmware despite exact application payload comparisons. No guest speed is used as a physical measurement.

### CPU cost of checking data on the host

The TCP checker now reuses the transmit and receive buffers. It still verifies every byte, including the short writes at the beginning and the partial block at the end. [These 24 self-tests](results/checker-veth.csv) used virtual Ethernet on one Linux machine. Each sent 768 MiB plus 3 bytes over IPv4 and 768 MiB plus 7 bytes in the opposite direction over IPv6, alongside the UDP echo check. All 36 GiB plus the tails matched. The interfaces reported no drops or errors.

| MTU | Total CPU seconds, before → after | Paired CPU change | Slowest TCP stream, before → after |
|---:|---:|---:|---:|
| 1500 | 3.84 → 1.76 | −55.3% | 817 → 246 ms |
| 7500 | 3.91 → 1.70 | −56.3% | 808 → 232 ms |

We ran six pairs per MTU and alternated which checker ran first. CPU includes the whole self-test and its children. The stream times cover data transfer and validation. The table shows medians and the median of the six paired CPU changes. Both measures fell in all 12 pairs. This measures the test programs. The physical USB path can still limit throughput.

### Latency and mixed traffic in Linux guests

The optional one-frame firmware tells the Linux driver to finish each transfer as soon as the first Ethernet frame arrives. With the driver at 400 µs, a 100-ping run had the following results. Each guest used two simulated SuperSpeed ports. Linux handled Ethernet framing and the firmware handled the control requests.

| Guest kernel | Frame cap | Median RTT | p95 RTT | Timer flushes, left / right |
|---|---:|---:|---:|---:|
| 7.3.1 | 10 | 2.840 ms | 3.270 ms | 102 / 102 |
| 7.3.1 | 1 | 0.470 ms | 0.676 ms | 0 / 0 |
| 6.18.55 | 10 | 2.910 ms | 3.220 ms | 102 / 101 |
| 6.18.55 | 1 | 0.535 ms | 0.789 ms | 0 / 0 |

Both kernels also passed at 40 and 0 µs, then again at 400 µs. The one-frame build recorded zero timer flushes throughout. The ten-frame build with a 40 µs timer gave median RTTs of 0.735 and 0.802 ms respectively. All 1,600 pings returned. One frame per transfer also passed [72 forced queue stalls](results/queues-latency.csv), delivering all 36,864 numbered frames with zero TX drops. The tradeoff is that ten full-sized frames now take ten USB transfers where they used to take one.

#### Adaptive timer

**These tests compare Linux driver behavior. They cannot establish cable speed.** A two-vCPU KVM guest ran both simulated USB devices and both ends of each test. The software bridge consumes guest CPU and has different timing from USB hardware. The [TCP trials](results/tuning-guest.csv) and [request timings](results/requests-guest.csv) include both kernels and all four batching profiles.

Each guest ran the stock 400 µs timer and the [adaptive timer](docs/bench.md#adaptive-batching). Half ran the adaptive timer first. The tables below use the default 15 KiB / ten-frame firmware at MTU 1500. Arrows go from stock to adaptive. Each time is the median of the per-run statistic. Each throughput change is the median percentage change within a guest, so a busy guest gets the same weight as a fast one.

Each TCP load ran for three seconds after a one-second warm-up with 240 pings during the measurement. The first three rows pace both directions. The next two run an unrestricted transfer alongside an independently paced 250 Mbit/s transfer the other way. The percentage counts the unrestricted receiver alone in those two rows. The last row uses both receivers combined.

| Forward / reverse, Mbit/s | 7.3.1 p95 ms | 7.3.1 throughput | 6.18.55 p95 ms | 6.18.55 throughput |
|---|---:|---:|---:|---:|
| 50 / 5 | 2.650 → 0.478 | 0.0% | 2.660 → 0.532 | 0.0% |
| 250 / 25 | 1.545 → 0.231 | 0.0% | 1.560 → 0.238 | 0.0% |
| 1,000 / 100 | 0.582 → 0.489 | 0.0% | 0.597 → 0.506 | 0.0% |
| Unrestricted / 250 | 2.025 → 1.920 | +3.5% | 4.960 → 4.965 | −1.6% |
| 250 / unrestricted | 2.075 → 1.735 | +3.8% | 4.810 → 4.845 | −1.0% |
| Forward only | 1.540 → 1.505 | +1.4% | 4.340 → 4.295 | −1.0% |
| Reverse only | 1.585 → 1.595 | +2.4% | 4.475 → 4.235 | +0.9% |
| Unrestricted duplex | 2.655 → 2.295 | +1.7% | 7.940 → 8.080 | −2.3% |

The largest repeatable gain was lower delay under moderate load. Saturated transfers showed small changes in both directions. An individual adaptive run on 7.3.1 reached only 864 Mbit/s at the 1,000 Mbit/s target and had a 9.56 ms p95 at 250/25. The tables include this run. The two-vCPU guest also runs the traffic generators, the 8051 simulator and the USB/IP bridge.

With 60 KiB blocks and 40 frames, the 1,000/100 p95 fell from 1.76 to 0.64 ms on 7.3.1 and from 1.77 to 0.67 ms on 6.18.55. The unrestricted forward rate on 6.18.55 fell 5.4%. With seven frames at MTU 8178, counting packets alone in a pilot cost about 20% in one direction on 7.3.1. Including the byte rate kept the paired one-way changes between −2.1% and +2.5% across both kernels.

The 32 guests ran 512 load tests with 122,880 ping replies. They reported no missed pings, interface drops or errors. There were 21 TCP retransmissions with stock settings and 27 with tuning. See [how to reproduce the tests](docs/bench.md#guest-comparisons).

#### TCP requests and short files

The client sends a 64-byte request on a persistent connection with TCP_NODELAY. It waits for the entire reply, verifies the bytes and then starts the next request. The timed interval excludes the wait before a request. Each continuous run used eight warm-ups and 100 measured exchanges per size. The burst test alternated ascending and descending sizes, with two warm-ups and 20 measurements per size after a 35 ms pause.

| Median time, ms | 7.3.1 | 6.18.55 |
|---|---:|---:|
| Idle ping | 2.760 → 0.511 | 2.865 → 0.573 |
| 64 bytes continuous | 2.801 → 0.168 | 3.003 → 0.174 |
| 4 KiB continuous | 2.804 → 0.196 | 2.976 → 0.203 |
| 64 KiB continuous | 1.926 → 0.520 | 2.390 → 0.465 |
| 64 bytes after 35 ms | 3.034 → 0.684 | 3.250 → 0.730 |
| 4 KiB after 35 ms | 3.166 → 0.734 | 3.189 → 0.823 |
| 64 KiB after 35 ms | 3.167 → 1.514 | 3.179 → 1.472 |
| 256 KiB after 35 ms | 4.462 → 3.605 | 3.261 → 3.261 |
| 1 MiB after 35 ms | 8.872 → 9.180 | 7.118 → 9.501 |
| 4 MiB after 35 ms | 27.664 → 27.356 | 22.275 → 29.239 |

Small replies benefited most. At 1 MiB and above, the first packets can leave in small groups before the 10 ms sampling interval ends. These transfers sometimes took longer with the adaptive timer. The client verified all 19,200 continuous replies across the four profiles and all 1,920 replies after a pause on the ten-frame and two-frame profiles.

#### Application response during a transfer

The [interactive tests](results/traffic-guest.csv) add a separate TCP connection to the eight loads above. The first host sends one 64-byte request every 20 ms, always in the same direction. The second host replies with 4 KiB. For an unrestricted download, the reply shares the direction of the large transfer. Each kernel ran both timer orders. All 7,680 timed replies matched and none started a full interval late.

| Forward / reverse, Mbit/s | 7.3.1 reply p95 ms | 6.18.55 reply p95 ms |
|---|---:|---:|
| 50 / 5 | 2.669 → 0.691 | 2.666 → 0.745 |
| 250 / 25 | 1.643 → 0.307 | 1.657 → 0.339 |
| 1,000 / 100 | 0.705 → 0.553 | 0.667 → 0.622 |
| Unrestricted / 250 | 1.759 → 2.089 | 5.338 → 5.528 |
| 250 / unrestricted | 1.992 → 1.982 | 5.074 → 5.433 |
| Forward only | 1.749 → 1.601 | 4.218 → 4.657 |
| Reverse only | 1.513 → 1.812 | 4.652 → 4.536 |
| Unrestricted duplex | 2.699 → 2.674 | 8.978 → 9.240 |

At 250/25 the reply p95 fell by about 80% with the same delivered rate. Total guest CPU use went from 0.47 to 0.56 cores on 7.3.1 and from 0.56 to 0.67 on 6.18.55. At 1,000/100, p95 improved but p99 increased on both kernels. Under unrestricted load the adaptive timer sometimes hurt both metrics. For example, on 7.3.1 with 250 Mbit/s coming back, the unrestricted upload rate fell 4.9% as the reply p95 increased by 0.33 ms.

#### TCP buffers on a busy link

The [socket buffer tests](results/window-guest.csv) keep adaptive batching on throughout. Each guest compares Linux's usual TCP buffers with a request for 320 KiB per send and receive buffer on the bulk sockets. Linux reported 640 KiB for each on the client. The separate 4 KiB replies use their usual socket settings in both cases. Both kernels ran both orders with ten frames at MTU 1500.

| Forward / reverse, Mbit/s | 7.3.1 reply p95 ms | 7.3.1 throughput | 6.18.55 reply p95 ms | 6.18.55 throughput |
|---|---:|---:|---:|---:|
| Unrestricted / 250 | 2.421 → 1.690 | −1.3% | 5.244 → 3.161 | +3.4% |
| 250 / unrestricted | 2.341 → 1.639 | +4.1% | 5.106 → 2.801 | +3.1% |
| Forward only | 1.653 → 1.447 | −1.6% | 4.646 → 2.743 | −4.4% |
| Reverse only | 1.721 → 1.710 | −3.0% | 4.803 → 2.561 | +0.7% |
| Unrestricted duplex | 2.834 → 2.773 | −4.3% | 9.221 → 5.323 | +2.8% |

With 250 Mbit/s of competing traffic, limiting the bulk sockets cut reply p95 in both directions on both kernels. On 7.3.1, limiting a download alone barely changed reply p95 and cost 3% of throughput. These 64 tests included 7,680 verified replies with no late starts and 15,360 pings without loss. TCP retransmissions increased from one to nine. Neither the network interfaces nor the schedulers reported drops.

Try `--tcp-buffer-bytes 327680` alongside `--reply-bytes 4096` for this comparison. Applications that control the bulk sockets can request the same size with `SO_SNDBUF` and `SO_RCVBUF`. Compare with the application's normal settings first. A small fixed buffer can limit throughput, especially over a longer path. These figures come from the simulated link.

#### UDP delivery and delay

The [256 UDP runs](results/udp-guest.csv) used MTU 1500 with the ten-frame and forty-frame builds. Each kernel ran both timer orders. We ran the complete set with the usual socket buffers, then repeated it with a 1 MiB request per test socket. The client reported 212,992 bytes by default and 2,097,152 bytes with the request. The system limits stayed unchanged.

| UDP socket setting | Missing / offered | Loss | Receive-buffer overflows |
|---|---:|---:|---:|
| Linux defaults | 14,180 / 33,049,781 | 0.0429% | 23,214 |
| 1 MiB request | 0 / 33,050,962 | 0% | 0 |

The Linux overflow counter includes the warm-up. The iperf3 counts exclude it. There were no scheduler drops, interface errors or drops, UDP checksum errors, send-buffer errors, IP fragments or missed pings. With the default buffers the ten-frame build lost 2,355 packets with the stock timer and 5,407 with adaptive timing. The forty-frame build lost 4,182 and 2,236 respectively. Changing the timer alone did not reliably prevent loss.

For applications losing datagrams to socket pressure, try a larger receive buffer. To reproduce this test, use `--datagrams --udp-buffer-bytes 1048576`. This asks iperf3 to set both send and receive buffers. Compare `UDP_lost` and `RX_buf` with the defaults before adopting a setting.

The table uses the **ten-frame build and the 1 MiB request**. Each cell gives the median across kernels and test orders, from stock to adaptive. The 100 and 1,250 Mbit/s rows include both directions tested separately. The p95 column times concurrent pings. Jitter measures variation in the arrival times of UDP packets at the receiver. CPU includes the simulated bridge.

| Payload bytes | Target Mbit/s | Received Mbit/s | Ping p95 ms | UDP jitter ms | Busy cores |
|---:|---:|---:|---:|---:|---:|
| 128 | 25 | 24.99 → 25.00 | 1.705 → 0.272 | 0.0837 → 0.0233 | 0.72 → 1.19 |
| 128 | 100 | 100.00 → 100.00 | 1.430 → 0.273 | 0.0206 → 0.0174 | 1.16 → 0.81 |
| 512 | 250 | 249.94 → 249.98 | 1.465 → 0.268 | 0.0593 → 0.0243 | 0.99 → 0.61 |
| 1472 | 500 | 499.84 → 499.97 | 1.520 → 0.268 | 0.0942 → 0.0319 | 0.88 → 0.57 |
| 1472 | 1,250 | 1249.97 → 1249.99 | 1.450 → 0.285 | 0.0165 → 0.0157 | 1.29 → 1.01 |
| 1472 | 1,800 | 1799.27 → 1799.33 | 1.650 → 0.343 | 0.0363 → 0.0408 | 1.54 → 1.31 |

At 1,800 Mbit/s, the forty-frame build with adaptive timing used 0.77 cores while ping p95 rose to 0.439 ms. Its UDP jitter was 0.0223 ms. At 25 Mbit/s with small packets, adaptive timing used more CPU on both builds because the sender frequently sent one or two packets per USB transfer.

#### One-way UDP at 24,400 packets per second

The [timer trials](results/packet-timer-guest.csv) tested a sender that normally picks 10 µs at this packet rate. Each experiment added one step at 22,000 outgoing packets/s and kept it down to 20,000. The sender had to transmit over 32 packets per packet received to enter the step. The 15 µs version stayed there above a ratio of 16 to 1. The receiver kept its quiet setting of 5 µs. `step_us` identifies the experiment and `step_enabled` distinguishes the two passes, including control cases outside this range.

Each row summarizes 16 pairs on the ten-frame build at MTU 1500. Both kernels ran both orders. We sent 128 bytes at 25 Mbit/s, 256 at 50, 512 at 100 and 1,472 at 288. This kept the packet rate nearly constant. Each UDP run used a 1 MiB socket buffer request. Half included a separate 4 KiB TCP reply every 20 ms. Each experiment has its own baseline.

| Extra step | Traffic with UDP | Sender USB transfers | Ping p95 ms | Ping p99 ms | UDP jitter µs | Reply p95 ms | Reply p99 ms |
|---|---|---:|---:|---:|---:|---:|---:|
| 15 µs | Ping | 57,001 → 33,749 | 0.280 → 0.242 | 0.347 → 0.299 | 25.8 → 31.7 | — | — |
| 15 µs | Ping and TCP replies | 57,499 → 33,798 | 0.298 → 0.249 | 0.560 → 0.327 | 28.4 → 32.6 | 0.458 → 0.362 | 0.669 → 0.536 |
| 20 µs | Ping | 56,494 → 33,684 | 0.304 → 0.224 | 0.397 → 0.284 | 27.6 → 41.2 | — | — |
| 20 µs | Ping and TCP replies | 55,719 → 33,847 | 0.307 → 0.224 | 0.602 → 0.349 | 27.0 → 39.2 | 0.471 → 0.373 | 0.671 → 0.500 |

Both settings reduced the transfer count and ping p95 in every pair. Reply p95 also fell in every pair that included TCP. The 15 µs step cost less in UDP jitter. Its median increase was 5.9 µs in the ping-only comparison, versus 13.6 µs with the 20 µs step.

CPU figures need care. In the 15 µs experiment with TCP replies, the guest reported a change from 1.21 to 0.43 busy cores. The host measured the entire QEMU process at 1.83 and 1.84 cores respectively. Those host measurements cover each complete trial, including setup and warm-up. Fewer USB transfers did not translate into a host CPU saving in this test.

The CSV also includes 128-byte controls at 5, 12, 40 and 100 Mbit/s. Across all 256 tests, all 24,100,547 UDP packets and 61,440 pings arrived. All 15,360 TCP replies matched and none started a full interval late.

#### Small packets with a busy return path

The [next 336 tests](results/small-packets-guest.csv) compared the adaptive timer with and without the 15 µs step. We kept the one-way rule and let small frames qualify even with substantial return traffic. See the [timer thresholds](docs/bench.md#adaptive-batching). Each guest used 15 KiB blocks, ten frames and MTU 1500. Both kernels ran both orders, with seven rates or packet sizes per comparison. Each row gives the median of 28 paired percentage changes. Negative time changes mean shorter delays. The jitter column refers to forward UDP.

| Workload | Forward USB transfers | Ping p95 | Reply p95 | Reply p99 | UDP jitter |
|---|---:|---:|---:|---:|---:|
| 128-byte UDP, TCP back at 16–250 Mbit/s | −35.9% | −19.1% | −19.0% | −21.1% | +17.9% |
| UDP both ways, 12–288 Mbit/s each | −14.4% | −31.9% | −26.6% | −26.8% | −8.7% |
| 128–1,472-byte UDP, 80 Mbit/s TCP back | −18.0% | −12.1% | −10.2% | −7.1% | +6.6% |
| 128–1,472-byte UDP, one way | −40.8% | −12.5% | −17.0% | −22.1% | +20.3% |
| TCP, one way | −0.1% | −2.7% | −8.7% | −11.1% | — |
| TCP, 10 to 1 | +0.3% | +2.2% | −3.7% | +14.9% | — |

With UDP in both directions, the median 4 KiB reply p95 fell from 1.07 to 0.73 ms. With one-way UDP at roughly 24,400 packets/s the sender needed fewer USB transfers in all 28 pairs. Reply p95 fell in 24, with a median jitter increase of 5.1 µs. The 15 µs step is enabled in the opt-in helper.

The two TCP controls ran at 200–450 Mbit/s. The helper spent only 0.31 seconds at 15 µs across about 580 seconds of combined worker time in those controls. Their variation gives little evidence of a TCP benefit from this particular step. Three requests started late during one Linux 7.3.1 session. Reply p95 reached 16.54 ms at 300/30 and the foreground delivered 290 Mbit/s. We kept the run in the table.

All 19,904,590 UDP packets and 80,640 pings arrived. All 40,320 replies matched. The guest counted 30 TCP retransmissions, no interface or queue drops and no UDP receive errors.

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

### Four frames per 15 KiB transfer at MTU 3750

At MTU 3750, four full packets fit in one 15,360-byte transfer. The [four-frame firmware](results/queues-mtu3750.csv) delivered all **18,432** frames in the same 25 ms stall test. The ten-frame firmware lost **1,126**, all counted by Linux as TX drops. A separate run lost zero and 1,123 respectively. Each cell below counts missing frames across twelve bursts of 256 frames.

| Guest kernel | Frame limit | 400 µs | 40 µs | 5 µs |
|---|---:|---:|---:|---:|
| 7.3.1 | 10 | 27 | 87 | 378 |
| 7.3.1 | 4 | 0 | 0 | 0 |
| 6.18.55 | 10 | 28 | 110 | 496 |
| 6.18.55 | 4 | 0 | 0 | 0 |

Run `make vm-test-queues-mtu3750` on each kernel. Save both `build/queue-3750-*.log` files after each run and pass the four logs to `python3 -B tools/report.py --queues --csv`.

### Two frames per 15 KiB transfer at MTU 7500

The [MTU 7500 test](results/queues-mtu7500.csv) compares two frame limits with the same 15,360-byte blocks and stock transfer sizes. The two-frame firmware fills its frame count before a third large packet can overflow the block. Each cell below counts missing frames out of 1,536 offered across twelve bursts. We held USB completions for 25 ms in each burst to force the sender's queue to fill.

| Guest kernel | Frame limit | 400 µs | 40 µs | 5 µs |
|---|---:|---:|---:|---:|
| 7.3.1 | 10 | 22 | 82 | 277 |
| 7.3.1 | 2 | 0 | 0 | 0 |
| 6.18.55 | 10 | 23 | 77 | 313 |
| 6.18.55 | 2 | 0 | 0 | 0 |

The two-frame build delivered all 9,216 frames. The ten-frame build lost 794, all accounted for by Linux TX drops. Separate runs before and after this test found zero drops at two frames and 884 and 956 respectively at ten. These forced stalls do not predict the loss rate of a normal cable transfer. One exploratory run at MTU 7648 failed a combined queue and ordering assertion. The immediate repeat passed. After separating the checks and waiting for the drop counters, both kernels passed another 36 bursts each at 7648. The two-frame profile targets MTU 7500.

Both kernels queued 29 USB transfers. Linux 7.3.1's byte queue limits (BQL) counted up to 445,440 bytes in flight. Linux 6.18.55 exposed the same settings but reported zero bytes in every burst. On this older kernel, setting a BQL cap alone gives no evidence that the USB driver enforces it.

Reproduce with `make vm-test-queues-mtu7500` on each kernel and save both `build/queue-7500-*.log` files after each run. Pass the four logs to `python3 -B tools/report.py --queues --csv`.

### Filling a 15 KiB transfer

We repeated the [forced stalls at the largest untagged MTU](results/queues-fit.csv) for each frame count. Both kernels reached 29 outstanding transfers in every burst. All **64,512** frames arrived in order. Linux counted zero TX drops and never ran out of bytes before reaching the frame limit during a stall.

| Frame limit | Usual test MTU | Largest MTU that fits | Extra IP bytes per full block | Frames delivered |
|---:|---:|---:|---:|---:|
| 10 | 1500 | 1512 | 120 | 36,864 / 36,864 |
| 4 | 3750 | 3812 | 248 | 18,432 / 18,432 |
| 2 | 7500 | 7648 | 296 | 9,216 / 9,216 |

These are packing limits. Actual throughput also depends on the mixture of data packets and acknowledgments, driver padding and the USB controllers. Use `make vm-test-queues-fit` on both kernels to repeat the test.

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
