# PL2701 NCM

Network-only firmware for the j5create JUC500 USB bridge. Plug the ends into two SuperSpeed hosts and each sees one CDC-NCM Ethernet interface. The PL2701's 8051 handles USB control requests and link state. Its hardware FIFOs carry the traffic directly between the hosts. Linux uses the stock `cdc_ncm` driver. The USB configuration has no disk, HID or Wormhole interface.

**Bench status, 30 December 2026.** Earlier RAM builds measured **4.60–4.64 Gbit/s aggregate TCP** at MTU 1500 versus 2.99 Gbit/s on the original RNDIS configuration of the same diagnostic cable. A jumbo run reached 4.80 Gbit/s. These are short, same-host tests on separate AMD controllers. Idle ping increased from 0.11 to 2.7 ms with the Linux NCM defaults. See [measurements and limitations](RESULTS.md) and [individual trials](results/trials.csv).

The current default is 15 KiB with **10 frames per transfer**. The 12-frame profile was about 1% faster in short physical runs. When we forced the Linux USB queue to fill in [two rounds of guest tests](RESULTS.md#repeat-after-the-reset-and-reopen-fixes), the 10-frame profile delivered all 73,728 test frames and the 12-frame profile lost 2,139. That stress test concerns MTU 1500. Its loss rates do not describe ordinary cable use.

There is an unresolved hardware failure. After many firmware switches and diagnostic reads, endpoint zero on both ends timed out. Network data still passed, then resetting the USB connection left the cable unable to enumerate. Both plugs must lose power together to restart the MCU. **No persistent changes were made to the cable.** An ordinary factory cable cannot use this RAM loader.

## Builds and evidence

| Build | Dependencies on the cable | What has been tested |
|---|---|---|
| Git tag `bench-irq8` | On-chip mask ROM and resident V9b lab patch | Physical dual-controller loopback. Two separate 8-byte speed packets. |
| `make image` | Same ROM and V9b, with a guarded host-side installer | Current C control path, single 16-byte speed packet. Tested with native mocks, 8051 simulation and Linux USB/IP. Physical retest pending. |
| `make large-sim`, `make jumbo-sim` | Separate V9b lab builds with 60 KiB blocks | 40 frames for standard MTU or 7 frames for jumbo. Requires host tuning. Physical speed and reliability are unknown. |
| `make standalone` | Mask ROM entry points and the board's original settings | Independent C code and jump table. Runs against the captured mask ROM in simulation and with a Linux guest. No V9b request or firmware update endpoint. No physical test or flash installer. |

The sparse Intel HEX files in `build/` are **not flash images**. No vendor firmware, bootloader or proprietary application is distributed. The [MIT license](LICENSE) covers this project's code.

## Build and test without a cable

Use GNU Make, Python 3.11+, a native C17 compiler, SDCC for MCS-51 including `sdas8051`, uCsim `s51` and libusb-1.0 development headers. Debian/Ubuntu package names include `build-essential python3 sdcc sdcc-ucsim libusb-1.0-0-dev`. The Makefile also detects the unpacked Arch tools under `build/compiler/usr/bin`.

```sh
make test wire
make size sim adapter-sim standalone-sim loader-test
```

- `test` runs native control and hardware-register tests. `wire` only compiles the separate raw transport tester.
- `size` and `sim` measure and execute a small-model unit test. The actual firmware uses the large memory model. `adapter-sim` and `standalone-sim` build and run those linked 8051 programs.
- `loader-test` tests interrupted installation, restoration and identity checks with a simulated cable.
- `make vm-test-large` and `make vm-test-jumbo` test the optional 60 KiB settings. They adjust the driver's TX limit on both simulated interfaces.
- `make vm-test-queues` compares the 10- and 12-frame profiles under backpressure. `make vm-test-queues-jumbo` compares the 7- and 40-frame profiles at MTU 8178. These tests use Python 3.12+ and a guest kernel with tracefs, the function graph tracer and byte queue limits. The guest pauses USB completions. All tracing and queue settings are confined to the guest.
- `make vm-test` or `make vm-test-standalone` boots a diskless Linux guest with a pair of simulated SuperSpeed ports. Linux sends requests to the linked 8051 firmware in uCsim. The guest checks driver binding, link state, scoped IPv6, UDP, TCP, reconnects and jumbo frames. This test needs a local x86-64 kernel and userspace matching [tests/vm.py](tests/vm.py), including QEMU, bsdcpio, iproute2, ethtool, ping and the vhci_hcd and cdc_ncm modules. Set `TEST_KERNEL` to an installed release to test a different kernel.
- `make vm-test-hs` enumerates the standalone firmware at USB High Speed, first with a mismatched peer and then with both plugs at 480M. Supply `V9B` to execute both EP0 packets of the USB 2 configuration through the original mask ROM.
- With the owner's known 64 KiB CODE capture, `make rom-sim rom-soak vm-test-rom V9B=/absolute/path/to/lab-code.bin` also exercises mask-ROM startup, concurrent EP0 requests, timer interrupts and Linux enumeration through the ROM. The soak runs 131,072 reads by default. Supply `TEST_BOARD=/absolute/path/to/nor-16m.bin` to exercise this cable's original settings and serial in the SPI model. Otherwise the tests use a synthetic board. See [test boundaries](docs/design.md).

## Standalone patch for offline testing

```sh
make standalone-sim
python3 -B tools/standalone.py /path/to/owner-backup.bin build/standalone/unit.bin
```

This writes a new 8 KiB simulator input file. The tool reads just the first 512 bytes of the owner's saved NOR to check the board layout and derive the six-byte seed from the serial. No external patch code, factory strings or virtual disk contents go into the output. The backup and generated files should stay private. This file is only the patch region. Do not write it to the cable. The standalone design still needs physical validation and independent recovery.

The shared [strict C workflow](.github/workflows/ci.yml) checks formatting, GCC diagnostics and static analysis, Clang with ASan and UBSan, and SDCC plus simulator tests. Its provider revision is pinned to a local commit in `codeandsolder/ci-workflows` and must be published before GitHub can fetch it.

## Using it

The [bench guide](docs/bench.md) covers volatile installation, verification, rollback and benchmarking on the exact development fixture. The installer targets a known, already modified V9b cable and checks the physical socket, speed, serial hash, loader and CODE preimage. Use it on trusted machines only. The lab channel has privileged access to the device.

No IP configuration is embedded. The hosts can use automatically assigned IPv6 link-local addresses. For example, on Linux find an address with `ip -6 addr show dev INTERFACE scope link` and ping it from the other host with `ping -6 PEER_ADDRESS%LOCAL_INTERFACE`. For IPv4 use normal host networking configuration. No DHCP server runs on the MCU.

Use two SuperSpeed ports with the RAM build. The standalone model also supports a pair of High Speed ports in simulation. It keeps carrier down on a mixed 480M/5000M pair or at Full Speed. USB 2 hardware, suspend/resume and Windows are unverified. The descriptors target the [standard Windows NCM driver](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/supported-usb-classes) too. There is no custom Windows driver or INF.
