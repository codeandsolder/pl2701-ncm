# Development cable runbook

These commands are for the existing idle, modified V9b cable on this Linux bench. They do not support retail firmware. Both ends are normally on the same host's direct SuperSpeed ports 4-1 and 6-1. The installer checks the serial hash in [fixture.py](../tools/fixture.py), USB identity, link speed and resident loader. Keep both computers trusted and physically accessible.

## Before installation

Disconnect both ends at once for at least five seconds if the MCU needs a cold restart. Reconnect both plugs to the original sockets. Look for two 0711:7500 devices at 5000M. If a port fails to enumerate or an identity check fails, stop. The installer cannot fix an absent USB device.

Build from the project root. Host dependencies include libusb, PyUSB, iproute2, psmisc, util-linux, ethtool, iputils and iperf3. The commands below use the prepared Python environment. For a fresh checkout, create it with `python3 -m venv build/venv` and install `pyusb==1.3.1` there. Review the code before running it with USB and network administration privileges.

```sh
make test adapter-sim loader-test
lsusb -d 0711:7500
lsusb -t
ip -br addr
lsblk -o NAME,TRAN,MOUNTPOINTS
```

Choose the current RAM build or reproduce the measured version. With SDCC 4.6.0 #16555 the latter produces SHA-256 `17b37a92e9cc67f464f27b3a8e3e5c64237dcc2927e9145293ee0db77c27937e` for `active.ihx`. Always run the current host tools, including when using the older IHX and map. Keep that pair unchanged until rollback completes.

```sh
# To select the version with physical measurements
bench=$(mktemp -d "$PWD/build/bench.XXXXXX")
git archive bench-irq8 | tar -x -C "$bench"
PATH="$PWD/build/compiler/usr/bin:$PATH" make -C "$bench" image adapter-sim
image="$bench/build"
sha256sum "$image/active.ihx"

# To select the current development build instead
# image="$PWD/build"
```

The V9b reference can be a previously captured `lab-code.bin` or an 8 KiB snapshot of the installed V9b patch. The snapshot action reads both ends and only creates a new file if the known V9b hash matches. The full CODE file is needed only for ROM emulation. Treat both as local files.

```sh
reference="$PWD/build/v9b.patch"
sudo build/venv/bin/python -B tools/live.py "$reference" snapshot
sudo build/venv/bin/python -B tools/live.py "$reference" verify
```

The snapshot command refuses to overwrite an existing file. On subsequent attempts only verify the existing reference. Make sure both interfaces are idle and the virtual disk has no users or mounted filesystems. Close programs holding HID, storage or USB handles. The host checks these conditions before making changes.

## Run the network firmware in RAM

```sh
sudo build/venv/bin/python -B tools/live.py "$reference" install --build "$image"
lsusb -t
ip -br link
```

Before writing RAM the installer compares the Intel HEX coverage and XDATA layout to the linker map and checks the loader's region table, entry points and calls. These checks detect some build errors and mix-ups. Use only a trusted local build. The installer unbinds this cable's interfaces, activates the loader, stages and verifies every section and reads back both full images. It checks configuration and MAC descriptors, then re-enumerates only the identified ports and verifies the active image. Each end should now bind `cdc_ncm` with a different MAC. Both ends must activate their data interface before the carrier comes up.

For a cable between two different machines, the optional `--port 4-1` or `--port 6-1` mode requires that the other plug be physically disconnected throughout installation. It is simulated only. One end must remain powered or the lab image reloads from NOR. The two-ended verification and benchmarks below require both ends on this same host.

## Check, measure and restore

Each network test creates temporary namespaces to prevent local delivery. Existing non-link-local addresses, a bridge master or a default route make the tool refuse the test. The tests restore the initial MTU and administrative state on normal exit. Network management software may resume configuring the returned interfaces.

```sh
sudo python3 -B tools/autolink.py
sudo python3 -B tools/check.py --mtu 1500 --mib 512
sudo python3 -B tools/check.py --mtu 7500 --mib 128
sudo python3 -B tools/reconnect.py
mkdir -p build/results
sudo python3 -B tools/bench.py cdc_ncm --seconds 6 --repeat 3 >build/results/ncm.jsonl
sudo python3 -B tools/bench.py cdc_ncm --seconds 60 --directions both >build/results/long.jsonl
python3 -B tools/report.py build/results/ncm.jsonl build/results/long.jsonl
```

For paced IPv4 UDP, `--udp-mbps 2000 --directions both` offers 2,000 Mbit/s per direction. The default payload is the MTU minus 28 bytes. The IP don't-fragment flag is set. Use `--udp-length` for smaller payloads. Compare the receiver rates with the measured packet loss. Keep software-only smoke tests with the `veth` driver in a separate directory.

Use a new filename for each benchmark. `--tx-timer-usecs` and `--min-tx-pkt` temporarily change the Linux driver's settings. The default benchmark leaves them alone. `--streams` controls parallel TCP flows and `--mtu` sets both endpoints. `tools/report.py --csv` prints one row per trial. To measure a reference after restoration, use the same commands with driver `rndis_host` and a new filename.

There are two separate Linux-only experiments. `make large-sim` builds a 40-frame IHX and map in `build/large` for standard MTU. `make jumbo-sim` builds a 7-frame image in `build/jumbo` for jumbo MTUs through 8178. Use the chosen directory for both installation and rollback.

For either experiment, `tools/check.py --full-ntb` and `tools/bench.py cdc_ncm --full-ntb` set TX to the advertised size only after checking both receive limits. This is a temporary setting on both network interfaces. The Linux hosts in the guest requested smaller receive blocks at probe, got a STALL and retained the full 61,440-byte receive buffers. They defaulted to 16,385-byte sends until explicitly changed. Both experiments require this driver behavior. Leave the standard build at 15 KiB for normal use.

```sh
sudo build/venv/bin/python -B tools/live.py "$reference" restore --build "$image"
sudo build/venv/bin/python -B tools/live.py "$reference" verify
```

The normal rollback restores legacy hooks and the 4 KiB primary allocation, then re-enumerates the original configuration. A cold disconnect of **both ends together** also discards all RAM changes. USB reset alone does not reset the shared MCU.

To compare two prepared builds, use `switch --previous "$image" --build "$next"` in place of the restore action. Keep both directories. If only NTB sizes or the frame limit change in a single region of a compatible build, the installer commits that region once with interrupts masked. Otherwise it restores the known preimage and installs the new build. Both paths verify the entire new patch. After success use the new directory for rollback.

If an operation was interrupted and EP0 still works, `recover --build "$image"` checks both ends against the exact sequence of known intermediate images before attempting restoration. It rejects a busy command, latched failure or unknown bytes. A staged command is never blindly replayed. Keep the matching IHX and map. If EP0 has stopped responding, do a physical cold disconnect. Do not try to solve that failure with NOR programming.

## Optional framing check before installation

The raw test only works with the original V9b configuration and its default 400-byte overlay. It claims the vendor bulk interface on both ends while checking their identities and the overlay. It verifies both byte content and transfer boundaries and never detaches a network driver. With the verified 8 KiB snapshot as `reference`:

```sh
make wire
dd if="$reference" of=build/overlay.bin bs=1 skip=4608 count=400 status=none
sudo build/wire build/overlay.bin 4 "$(cat /sys/bus/usb/devices/4-1/devnum)" \
    6 "$(cat /sys/bus/usb/devices/6-1/devnum)" "$(cat /sys/bus/usb/devices/4-1/serial)"
```

If framing fails, check endpoint state before another trial. The raw tester is independent of the namespace tests. Do not run these operations concurrently.
