# PL2701 NCM

Experimental firmware that turns a **j5create JUC500** USB 3 transfer cable into an Ethernet link between two computers. Each end presents a single CDC-NCM interface. Linux uses its built-in `cdc_ncm` driver. No background service is required.

> [!IMPORTANT]
> The hardware tests used a cable already modified with the V9b lab loader. **The installer cannot convert a factory cable.** You can build and test the firmware without hardware. The standalone build has only run in simulation.

[Build and test](#build-and-test-without-a-cable) · [Firmware design](docs/design.md) · [Lab notebook](docs/research/README.md) · [Benchmarks](RESULTS.md) · [Fixture guide](docs/bench.md)

## Cable performance

Both plugs connected to separate AMD USB controllers on one Linux machine. The hosts ran in separate network namespaces at MTU 1500.

| Physical cable test | TCP, both directions combined | Idle ping |
|---|---:|---:|
| RNDIS reference, 2 × 6 seconds | 3.01 Gbit/s | 0.115 ms |
| CDC-NCM, 60 seconds | **4.61 Gbit/s** | 2.724 ms |

NCM sustained about **2.31 Gbit/s each way**. The Linux defaults also increased idle latency. Earlier short runs reached 2.44 Gbit/s one way at MTU 1500 and 2.50 Gbit/s with jumbo frames. See the [test conditions](RESULTS.md) and [individual trials](results/trials.csv).

The PL2701's 8051 handles USB control requests and link state. Hardware FIFOs move the payload directly between hosts. The firmware exposes no disk, HID or Wormhole interface.

The current default is 15 KiB with **10 frames per transfer**. The 12-frame profile was about 1% faster in short physical runs. When we forced the Linux USB queue to fill in [two rounds of guest tests](RESULTS.md#repeat-after-the-reset-and-reopen-fixes), the 10-frame profile delivered all 73,728 test frames and the 12-frame profile lost 2,139. That stress test concerns MTU 1500. Its loss rates do not describe ordinary cable use.

Repeated V9b diagnostic reads have stopped USB control requests on both ends, including during the initial read before installation. If both plugs disappear, disconnect both together for at least five seconds to restart the MCU. **No persistent changes were made to the cable.** An ordinary factory cable cannot use this RAM loader.

## Builds and evidence

| Build | Dependencies on the cable | What has been tested |
|---|---|---|
| Git tag `bench-irq8` | On-chip mask ROM and resident V9b lab patch | Physical dual-controller loopback. Two separate 8-byte speed packets. |
| `make image` | Same ROM and V9b, with a guarded host-side installer | Current C control path, single 16-byte speed packet. Passed physical IPv4, IPv6, one-sided reconnects and a verified rollback. The first Linux bind needed one retry on one end. |
| `make latency-sim` | Same RAM loader, 15 KiB with one frame per block | Both guest kernels sent every frame immediately. |
| `make mtu3750-sim`, `make mtu7500-sim` | Same RAM loader, 15 KiB with four or two frames per block | Set both hosts to the matching MTU. Both guest kernels passed the queue stress tests with the usual Linux transfer limits. |
| `make large-sim`, `make jumbo-sim` | Separate V9b lab builds with 60 KiB blocks | 40 frames for standard MTU or 7 frames for jumbo. Requires host tuning. Physical speed and reliability are unknown. |
| `make standalone` | Mask ROM entry points and the board's original settings | Independent C code and jump table. Runs against the captured mask ROM in simulation and with a Linux guest. No V9b request or firmware update endpoint. No physical test or flash installer. |

The sparse Intel HEX files in `build/` are **not flash images**. No vendor firmware, bootloader or proprietary application is distributed. The [MIT license](LICENSE) covers this project's code.

## Build and test without a cable

Use GNU Make, Python 3.11+, a native C17 compiler, SDCC for MCS-51 including `sdas8051`, uCsim `s51` and libusb-1.0 development headers. Debian/Ubuntu package names include `build-essential python3 sdcc sdcc-ucsim libusb-1.0-0-dev`. The Makefile also detects the unpacked Arch tools under `build/compiler/usr/bin`.

```sh
make test wire
make size sim adapter-sim standalone-sim loader-test bench-test
```

- `test` runs native control and hardware-register tests. `wire` only compiles the separate raw transport tester.
- `size` and `sim` measure and execute a small-model unit test. The actual firmware uses the large memory model. `adapter-sim` and `standalone-sim` build and run those linked 8051 programs.
- `loader-test` tests interrupted installation, restoration and identity checks with a simulated cable.
- `bench-test` checks the timer controller, traffic schedules and reports with Python alone. It needs no root access, compiler or VM.
- `make vm-test-large` and `make vm-test-jumbo` test the optional 60 KiB settings. They adjust the driver's TX limit on both simulated interfaces.
- `make vm-test-mtu3750` and `make vm-test-mtu7500` check the four- and two-frame builds. Use `make vm-test-queues-mtu3750` or `make vm-test-queues-mtu7500` to compare each with the ten-frame build under backpressure at its intended MTU. `make vm-test-queues-fit` checks the [largest MTUs that fit](docs/bench.md#choosing-a-frame-limit) for each frame count.
- `make vm-test-latency` compares the default and single-frame builds with sparse pings, then exercises both with TCP, UDP and reconnects.
- `make vm-test-tuning TUNING_ORDER=both` compares fixed and adaptive timers across one-way, asymmetric and duplex TCP in both test orders. It saves logs and CSVs in a new directory. Add `TEST_LOAD=interactive` for small replies during transfers, `followups` for the first reply after a download, `bursts` for files after a pause or `window` to compare TCP buffers. The [bench guide](docs/bench.md#guest-comparisons) also covers UDP, parallel IPv6 streams, CPU contention, MTU and firmware profiles.
- `make vm-test-queues` compares the 10- and 12-frame profiles under backpressure. `make vm-test-queues-jumbo` compares the 7- and 40-frame profiles at MTU 8178. These tests use Python 3.12+ and a guest kernel with tracefs, the function graph tracer and byte queue limits. The guest pauses USB completions. All tracing and queue settings are confined to the guest.
- `make vm-test` or `make vm-test-standalone` boots a diskless Linux guest with a pair of simulated SuperSpeed ports. Linux sends requests to the linked 8051 firmware in uCsim. The guest checks driver binding, link state, scoped IPv6, UDP, TCP, reconnects and jumbo frames. This test needs a local x86-64 kernel and userspace matching [tests/vm.py](tests/vm.py), including QEMU, bsdcpio, iproute2, ethtool, ping and the vhci_hcd and cdc_ncm modules. Set `TEST_KERNEL` to an installed release to test a different kernel.
- `make vm-test-hs` enumerates the standalone firmware at USB High Speed, first with a mismatched peer and then with both plugs at 480M. Supply `V9B` to execute both EP0 packets of the USB 2 configuration through the original mask ROM.
- With the owner's known 64 KiB CODE capture, `make rom-sim rom-soak vm-test-rom V9B=/absolute/path/to/lab-code.bin` also exercises mask-ROM startup, concurrent EP0 requests, timer interrupts and Linux enumeration through the ROM. Replace `rom-sim` with `rom-sim-profiles` to include all optional batching profiles in the ROM checks. The soak runs 131,072 reads by default. Supply `TEST_BOARD=/absolute/path/to/nor-16m.bin` to exercise this cable's original settings and serial in the SPI model. Otherwise the tests use a synthetic board. See [test boundaries](docs/design.md).

## Standalone patch for offline testing

```sh
make standalone-sim
python3 -B tools/standalone.py /path/to/owner-backup.bin build/standalone/unit.bin
```

This writes a new 8 KiB simulator input file. The tool reads just the first 512 bytes of the owner's saved NOR to check the board layout and derive the six-byte seed from the serial. No external patch code, factory strings or virtual disk contents go into the output. The backup and generated files should stay private. This file is only the patch region. Do not write it to the cable. The standalone design still needs physical validation and independent recovery.

The [GitHub Actions workflow](.github/workflows/ci.yml) checks formatting, GCC diagnostics and static analysis, Clang with ASan and UBSan, and SDCC plus simulator tests.

## Using it

The [bench guide](docs/bench.md) covers volatile installation, verification, rollback and benchmarking on the exact development fixture. The installer targets a known, already modified V9b cable and checks the physical socket, speed, serial hash, loader and CODE preimage. Use it on trusted machines only. The lab channel has privileged access to the device.

No IP configuration is embedded. The hosts can use automatically assigned IPv6 link-local addresses. For example, on Linux find an address with `ip -6 addr show dev INTERFACE scope link` and ping it from the other host with `ping -6 PEER_ADDRESS%LOCAL_INTERFACE`. For IPv4 use normal host networking configuration. No DHCP server runs on the MCU.

Use two SuperSpeed ports with the RAM build. The standalone model also supports a pair of High Speed ports in simulation. It keeps carrier down on a mixed 480M/5000M pair or at Full Speed. USB 2 hardware, suspend/resume and Windows are unverified. The descriptors target the [standard Windows NCM driver](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/supported-usb-classes) too. There is no custom Windows driver or INF.

## Optional Linux tuning

For an experimental comparison with the stock timer, run `sudo python3 -B tools/tune.py INTERFACE` on each Linux host. [Adaptive batching](docs/bench.md#adaptive-batching) gives light traffic a 5 µs timer and lets bulk traffic fill larger groups. Ctrl+C restores the previous timer. We measured the choices below in Linux guests. They still need a paired test on the cable.

| Workload | What to try | What to watch |
|---|---|---|
| Short requests or asymmetric traffic | [Adaptive timer](RESULTS.md#adaptive-timer) | Compare reply p95 and the delivered rate in each direction. Large files after a pause sometimes took longer. |
| Small replies during a large transfer | [Limit the bulk sockets' buffers](RESULTS.md#tcp-buffers-on-a-busy-link) | A smaller buffer can cut delay and also limit throughput. |
| UDP packet loss | [Check receive-buffer overflows](RESULTS.md#udp-delivery-and-delay) | Increase the receiver's buffer if it fills. Check jitter separately. |
| Direct link with jumbo packets | [Four frames at MTU 3750](RESULTS.md#four-frames-per-15-kib-transfer-at-mtu-3750) or [two at 7500](RESULTS.md#two-frames-per-15-kib-transfer-at-mtu-7500) | Match MTUs at both ends. The frame limit also applies to small acknowledgments. |
| Low latency with stock driver settings | [One frame per block](RESULTS.md#latency-and-mixed-traffic-in-linux-guests) | Each Ethernet frame costs a USB transfer. |

On the [development fixture](docs/bench.md#measuring-different-workloads) with NCM already active, this compares both timers under eight TCP loads while timing 4 KiB replies. The report shows the change in each direction and the change in reply latency.

```sh
sudo python3 -B tools/bench.py cdc_ncm --mixed --compare-adaptive --repeat 2 --reply-bytes 4096 >build/paired.jsonl
python3 -B tools/report.py build/paired.jsonl
```
