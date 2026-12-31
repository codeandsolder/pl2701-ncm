# Development cable runbook

These commands are for the existing idle, modified V9b cable on this Linux bench. They do not support retail firmware. Both ends are normally on the same host's direct SuperSpeed ports 4-1 and 6-1. The installer checks the serial hash in [fixture.py](../tools/fixture.py), USB identity, link speed and resident loader. Keep both computers trusted and physically accessible.

## Before installation

Disconnect both ends at once for at least five seconds if the MCU needs a cold restart. Reconnect both plugs to the original sockets. Look for two 0711:7500 devices at 5000M. If a port fails to enumerate or an identity check fails, stop. The installer cannot fix an absent USB device.

Build from the project root. Host dependencies include libusb, PyUSB, iproute2, psmisc, util-linux, ethtool, iputils and iperf3. The commands below use the prepared Python environment. For a fresh checkout, create it with `python3 -m venv build/venv` and install `pyusb==1.3.1` there. Review the code before running it with USB and network administration privileges.

```sh
make test adapter-sim loader-test
python3 -B tools/fixture.py
lsusb -d 0711:7500
lsusb -t
ip -br addr
lsblk -o NAME,TRAN,MOUNTPOINTS
```

`fixture.py` reads Linux's cached USB information without opening the cable. It exits successfully when both expected ends have the same network driver at 5000M and each has a network interface visible in this namespace. Look for `rndis_host` before installation and `cdc_ncm` afterwards. This check cannot tell whether the MCU still answers requests. The loader's `status` command sends diagnostic requests to the MCU.

Select the current build for the 15 KiB / 10-frame firmware. Keep its IHX and map unchanged until rollback completes.

```sh
image="$PWD/build"
sha256sum "$image/active.ihx"
```

To reproduce the earlier `bench-irq8` tests instead, build the tagged firmware with the following commands. SDCC 4.6.0 #16555 produces SHA-256 `17b37a92e9cc67f464f27b3a8e3e5c64237dcc2927e9145293ee0db77c27937e` for the older `active.ihx`. Always run the current host tools.

```sh
bench=$(mktemp -d "$PWD/build/bench.XXXXXX")
git archive bench-irq8 | tar -x -C "$bench"
PATH="$PWD/build/compiler/usr/bin:$PATH" make -C "$bench" image adapter-sim
image="$bench/build"
sha256sum "$image/active.ihx"
```

The V9b reference can be a previously captured `lab-code.bin` or an 8 KiB snapshot of the installed V9b patch. The snapshot action reads both ends and only creates a new file if the known V9b hash matches. The full CODE file is needed only for ROM emulation. Treat both as local files.

```sh
reference="$PWD/build/v9b.patch"
sudo build/venv/bin/python -B tools/live.py "$reference" snapshot
```

Skip `snapshot` if you already have the reference. Both `snapshot` and `install` verify the full patch on both ends. Use `verify` only for a separate diagnostic check. Repeated reads have caused both control endpoints to time out. Make sure both interfaces are idle and the virtual disk has no users or mounted filesystems. Close programs holding HID, storage or USB handles. The host checks these conditions before making changes.

The loader now spaces diagnostic requests across both plugs. It allows at least 1 ms after an eight-byte V9b CODE read and 0.5 ms after other diagnostic commands. This delay affects the loader only. It has no effect on network traffic.

## Run the network firmware in RAM

```sh
sudo build/venv/bin/python -B tools/live.py "$reference" install --build "$image"
lsusb -t
ip -br link
```

Before writing RAM the installer compares the Intel HEX coverage and XDATA layout to the linker map and checks the loader's region table, entry points and calls. These checks detect some build errors and mix-ups. Use only a trusted local build. The installer unbinds this cable's interfaces, activates the loader, stages and verifies every section and reads back both full images. It checks configuration and MAC descriptors, then re-enumerates only the identified ports and verifies the active image. If Linux leaves both verified NCM interfaces on a plug unclaimed, the installer tries one more `cdc_ncm` bind on that plug. Each end should now have a different MAC. Both ends must activate their data interface before the carrier comes up.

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

### Adaptive batching

For the network firmware on two Linux machines, run the following in a terminal on each host. Substitute its PL2701 interface name from `ip -br link`. Ctrl+C restores the previous timer and prints how long the driver spent at each setting. If another program changed the timer, the helper leaves that value in place.

```sh
sudo python3 -B tools/tune.py INTERFACE
```

Each host samples its counters every 10 ms. It uses a 5 µs timer for sparse traffic. This lets Linux group the first packets of a large reply before the next sample. Setting the timer to zero sends those packets individually and slowed short transfers in the guest tests.

Once the host is sending at least 4,000 packets/s, the helper uses the highest of three rates. These are sent packets/s, received packets/s and combined bytes/s divided by 1,514. Including incoming packets lets a busy receiver batch TCP acknowledgments. Counting bytes catches jumbo traffic that can fill the link at a low packet rate. Below 2,000 outgoing packets/s the helper returns to 5 µs regardless of incoming traffic.

| Timer | Switch up at | Switch down below |
|---|---:|---:|
| 5 µs | Initial setting | — |
| 10 µs | 4,000 outgoing packets/s | 2,000 outgoing packets/s |
| 15 µs | 22,000 outgoing packets/s under the conditions below | 20,000 outgoing packets/s or when neither condition still holds |
| 40 µs | 40,000 | 32,000 |
| 80 µs | 90,000 | 75,000 |
| 400 µs | 140,000 | 110,000 |

At medium loads the 15 µs step lets the driver group more packets in a busy stream of small frames or a mostly one-way transfer. To enter this step, the mean frame size across both directions must be at most 896 bytes, or the host must send more than 32 packets per received packet. Once there, it stays while either the mean is at most 1,024 bytes or the ratio exceeds 16 to 1. The 40, 80 and 400 µs bands take priority. The [packet tests](../RESULTS.md#one-way-udp-at-24400-packets-per-second) show the tradeoff between fewer USB transfers and greater UDP jitter.

The gap between thresholds keeps small fluctuations from triggering repeated changes. When the current send limit cannot hold the advertised number of full packets, the helper reports how many fit. It also checks whether the firmware's full transfer size would help. Otherwise it calculates the largest frame limit that would fit at this MTU, accounting for the space saved by a shorter pointer table. The helper only changes the timer.

On the same-host fixture, `--adaptive` starts a helper inside each namespace and stops both before returning the interfaces. The one-frame build (`make latency-sim`, directory `build/latency`) always fills its frame count on the first packet. Use that build with the stock timer.

### Measuring different workloads

Use `--compare-adaptive` to test the current timer and automatic batching on the same connection. It takes an idle sample before each pass. The first pair runs the fixed timer first. The second runs the adaptive timer first and reverses the order of the eight loads for both passes. Each half gets the same set of workloads. The report checks both timer restorations and separates the two settings. Its CSV identifies the pair, timer and trial within each pass.

```sh
sudo python3 -B tools/bench.py cdc_ncm --mixed --seconds 6 --repeat 2 --compare-adaptive >build/results/paired.jsonl
python3 -B tools/report.py build/results/paired.jsonl
python3 -B tools/report.py --timers build/results/paired.jsonl
```

The second table compares matching trials within each pair, then takes the median of those changes. Positive rate percentages mean higher throughput. Negative times mean lower latency. Check `duplex_fwd/rev_%` to see whether a gain in one direction hides a slowdown in the other. The return stream has its own `back_%` column. A dash means the metric was unavailable or a percentage had a zero denominator.

Use `--timers` to see how often each helper wakes up, how often it changes the driver timer and how long it uses each setting. One row covers one helper's full pass, including pauses. `CPU_%` measures its CPU time as a percentage of one core. Frequent changes on the receiving end can point to gaps between groups of TCP acknowledgments. Check the namespace as well as the interface name. Both hosts can call their interface `usb0`. Older logs may lack the namespace, CPU or sample counts.

Add `--checks` for the cable's short-request logs, `--tuning` for guest load tests or `--requests` for guest file tests. Combine these with `--timers --csv` to export the timer statistics. The single-frame build runs without a helper.

The same comparison works for UDP, parallel streams, custom rates and `--reply-bytes`. For one pass, omit `--compare-adaptive` to keep the current timer, use `--adaptive` to run the helper or set a fixed value with `--tx-timer-usecs`. For individual workloads and data integrity checks, use any of these commands.

```sh
sudo python3 -B tools/check.py --adaptive --mib 512 --requests 200 --bursts 20
sudo python3 -B tools/check.py --adaptive --mib 64 --followups 20 --download-kib 4096
sudo python3 -B tools/bench.py cdc_ncm --tcp-mbps 250 --return-mbps 25 --adaptive >build/results/mixed.jsonl
sudo python3 -B tools/bench.py cdc_ncm --return-mbps 250 --streams 4 --ipv6 >build/results/upload.jsonl
sudo python3 -B tools/bench.py cdc_ncm --mixed --reply-bytes 4096 --adaptive >build/results/interactive.jsonl
sudo python3 -B tools/bench.py cdc_ncm --mixed --reply-bytes 4096 --adaptive --tcp-buffer-bytes 327680 >build/results/bounded.jsonl
sudo python3 -B tools/bench.py cdc_ncm --datagrams --adaptive >build/results/udp-series.jsonl
sudo python3 -B tools/bench.py cdc_ncm --datagrams --adaptive --udp-buffer-bytes 1048576 >build/results/udp-buffer.jsonl
sudo python3 -B tools/bench.py cdc_ncm --udp-mbps 25 --udp-length 128 --udp-burst 8 --adaptive >build/results/udp-burst.jsonl
sudo python3 -B tools/bench.py cdc_ncm --udp-mbps 25 --udp-length 128 --return-mbps 8 --reply-bytes 4096 --adaptive >build/results/udp-return.jsonl
sudo python3 -B tools/bench.py cdc_ncm --udp-mbps 100 --udp-length 128 --directions fwd rev >build/results/small.jsonl
python3 -B tools/report.py build/results/{mixed,upload,interactive,bounded,udp-series,udp-buffer,udp-burst,udp-return,small}.jsonl
```

#### Throughput and return traffic

- `fwd` sends from 4-1 to 6-1. `rev` flips those roles. `both` runs both at the same time. `--streams` sets the number of foreground streams per direction. `--tcp-mbps` limits their total in each direction. Omit it for an unrestricted transfer.
- The report shows the one-way tests separately. For simultaneous traffic, `both_Gbps` gives the total and `duplex_fwd/rev` gives the two receiver rates over the same interval. Across repetitions each column uses its own median.
- With parallel TCP streams, check the CSV's `fwd_slowest_mbps` and `fwd_fastest_mbps` and their `rev_` counterparts. These are the individual receivers with the lowest and highest goodput in each direction. A stalled stream appears as zero even when the total looks healthy.
- `--return-mbps` starts a separate paced TCP stream in the other direction, alongside one-way TCP or UDP. It runs for one second longer to cover the full foreground test. The report lists delivered return Mbit/s separately. Its `gbps` field measures the foreground only. Use `--directions fwd` or `rev` to test one orientation, or omit the option to test each in turn.
- With a UDP foreground, `retx` counts retransmissions on the return TCP connection. `UDP_lost` counts missing foreground packets. `--udp-buffer-bytes` leaves the TCP connection's buffers alone. Use `--datagrams --return-mbps 8` or `make vm-test-tuning TEST_LOAD=udp TEST_RETURN_MBPS=8` for the whole UDP suite with 8 Mbit/s of TCP going the other way.

#### Ping and TCP replies

- The default ICMP interval is 10 ms. Set `--ping-ms` from 5 to 50. The tool takes about one second of idle samples, skips the first second of iperf3 traffic, then schedules probes for 80% of the measured interval to allow for scheduling delays. It checks that probes finished within the load window. `--csv` includes the sample count, losses, median, p95, p99 and maximum alongside each trial.
- `--reply-bytes 4096` measures application response time during the same load. The first host schedules a 64-byte TCP request to the second every 20 ms, even in reverse tests. Each reply comes back on the same connection, with TCP_NODELAY. Choose 64, 4096 or 65536 reply bytes. The client verifies every byte and excludes two warm-ups. The iperf3 throughput excludes the probes. Compare runs with the same reply size because these messages also use the link.
  - `probe_p95_ms` and `probe_p99_ms` time the send through receipt of the complete reply. `probe_scheduled_p95_ms` and `probe_scheduled_p99_ms` start at the scheduled send time, so they also count CPU delays and time spent waiting for earlier replies.
  - `probe_late` counts requests that started at least one full interval late. `probe_deadline_misses` (`miss_20ms` in the report) counts replies that took at least 20 ms from the scheduled start. A 46 ms stall can make two replies miss their deadlines even if the second round trip takes just 1 ms.
- `--tcp-buffer-bytes 327680` requests 320 KiB for the send and receive buffers of each iperf3 socket, including any return flow. The TCP probes keep their usual buffers. This can reduce the time a short reply spends behind bulk traffic. Too small a buffer also limits throughput. The operating system chooses the buffers when you omit the option. The CSV includes the request and initial client send and receive sizes. See the [paired comparison](../RESULTS.md#tcp-buffers-on-a-busy-link).

#### UDP packet sizes, jitter and loss

- `--ipv6` selects IPv6 for both data and probes. `--udp-mbps` sets the UDP rate per direction. The default payload is the MTU minus 28 bytes for IPv4 or 48 for IPv6. IPv4 sets the don't-fragment flag. Use `--udp-length` for smaller packets and compare delivered rates with packet loss.
- `--datagrams` runs the eight UDP workloads from the guest on either the cable or a test pair of virtual Ethernet devices. It caps the payload to fit the selected MTU and IP version. As with `--mixed`, the second repetition reverses the order. The CSV includes iperf3's receiver jitter in milliseconds for each direction. This measures how much the delay varies between UDP packets. The ping columns measure round trips separately.
- `--udp-burst 8` tells each iperf3 stream to send eight packets at a time at the same target bitrate. This works with `--datagrams` and `--udp-mbps`. Omit the option for normal pacing. Use `TEST_UDP_BURST=8` with `make vm-test-tuning TEST_LOAD=udp` for the same comparison in the guest. The packet count describes writes by the traffic generator. The driver decides how many packets to put into each USB transfer.
- For UDP, check `RX_buf` for full receive buffers. The CSV calls this `udp_rcvbuf_errors` and also records send buffer errors, checksum errors, total UDP input errors and `ip_fragments` across both namespaces. These Linux counters include the warm-up. Input errors can include the same events as buffer or checksum errors, so keep the counts separate. `UDP_lost` counts missing datagrams during iperf3's measured interval.
- If receive buffers overflow, repeat with `--udp-buffer-bytes 1048576`. This asks iperf3 for 1 MiB send and receive buffers on the test sockets. It leaves system limits alone. Choose a smaller value if either host rejects the request. The CSV distinguishes the request from the actual client socket sizes reported by iperf3. Omit the option for the operating system defaults.

#### Driver and queue settings

- `--mtu` sets both ends. `--tx-timer-usecs` and `--min-tx-pkt` set temporary Linux driver parameters. Set the timer to zero for immediate transmission or use at least 5 µs for batching. `--min-tx-pkt 65535` suppresses Linux's optional zero padding to a full block.
- `--bql-bytes` caps the driver's transmit byte queue on kernels with USB network byte accounting. Linux 6.18.55 accepted the setting but counted zero bytes with 29 transfers queued in the [MTU 7500 test](../RESULTS.md#two-frames-per-15-kib-transfer-at-mtu-7500). `--qdisc fq` or `--qdisc fq_codel` selects a scheduler inside the test namespaces. The payload checker accepts the same tuning options.
- With `tc` installed, `q_drops` counts packets discarded by the root queue on either transmitter. The CSV calls this `qdisc_drops`. The network driver may never see these packets. Compare this with `tx_drops` and TCP retransmissions separately. A dash or empty CSV field means the counter was unavailable.

#### Short transfers and pauses

- In `tools/check.py`, `--requests 200` measures 200 sequential 64-byte requests for each of three reply sizes (64 bytes, 4 KiB and 64 KiB). It uses one TCP connection per direction with TCP_NODELAY, IPv4 forward and IPv6 in reverse. It verifies every reply and excludes eight warm-up exchanges per size. The timer covers the client's write through receipt of the complete reply. Request, burst and follow-up tests allocate receive buffers before timing starts.
- `--bursts 20` measures 20 replies of each size after a 35 ms pause before each request. It adds 256 KiB, 1 MiB and 4 MiB replies, alternates size order and excludes two warm-up rounds. The pauses are outside the timed interval.
- `--followups 20` times the next 4 KiB reply after a download. It repeats each gap from [the guest test](#guest-comparisons) 20 times in each direction. `--download-kib` selects 256, 1024 or 4096 KiB.

To compare these timings on the cable, run both timers over the same connection. The second pair reverses the order of the timers, tests and directions. After all pairs, the checker restores the timers and verifies the simultaneous TCP and UDP traffic once. It writes the progress of that final check to standard error. The report requires both timer restorations and a successful payload check.

```sh
sudo python3 -B tools/check.py --compare-adaptive --repeat 2 --mib 64 --requests 200 --bursts 20 --followups 20 >build/checks.jsonl
python3 -B tools/report.py --checks build/checks.jsonl
python3 -B tools/report.py --checks --csv build/checks.jsonl >build/checks.csv
```

`fwd/v4` means the request goes from 4-1 to 6-1 and the reply travels back. `rev/v6` swaps them and uses IPv6. `change_%` is the median of the paired changes in reply p95. Negative values mean faster replies. Follow-up rows also show the median file time and the p95 of the [two waits combined](#guest-comparisons), in milliseconds. The CSV includes file p95 and the actual median pause for each pair.

Use fresh filenames for each run. To measure V9b after restoration, use `rndis_host` and omit NCM settings. Keep software-only smoke tests with the `veth` driver in a separate directory.

The NCM CSVs show each sender separately. The `fwd_tx_*` columns always count frames sent by the first interface, including TCP acknowledgments while the other end sends bulk data. The `rev_tx_*` columns count the second interface. Divide `fwd_tx_frames` by `fwd_tx_ntbs` for the first sender's mean frames per transfer. Compare `fwd_tx_bytes` with `fwd_tx_overhead` for framing cost. The `byte_limit`, `frame_limit` and `timeouts` counters record a packet that did not fit, a block hitting its frame limit and timer callbacks respectively. A timer can find no work, so the three counts need not add up to the number of transfers. These counters include warm-up, probes and any return flow. The application throughput columns use only the timed receiver intervals.

### Choosing a frame limit

| Intended use | Build directory | Host settings |
|---|---|---|
| Standard MTU, ten frames | `build` | MTU 1500 |
| Jumbo MTU, four frames | `build/mtu3750` | MTU 3750 on both hosts |
| Jumbo MTU, two frames | `build/mtu7500` | MTU 7500 on both hosts |
| Immediate transmission, one frame | `build/latency` | MTU 1500 through 8178, stock timer |
| Larger blocks, forty frames | `build/large` | MTU 1500 with `--full-ntb` |
| Larger blocks, seven frames | `build/jumbo` | MTU 8178 with `--full-ntb` |

For four jumbo frames per 15 KiB transfer run `make mtu3750-sim` and select `image="$PWD/build/mtu3750"` before installation. Use `--mtu 3750` with both the checker and benchmark. For two frames, replace 3750 with 7500 throughout. Both versions use Linux's usual transfer sizes. The frame limit is fixed when the firmware is built. Changing the host MTU leaves that limit unchanged.

On an untagged point-to-point link the largest MTUs that still fit ten, four or two full frames in 15 KiB are 1512, 3812 and 7648 respectively. Use matching MTUs at both ends. Keep MTU 1500 for a standard Ethernet path. At larger sizes, first check both directions with `tools/check.py --mtu` and the chosen size.

### Larger transfers

There are two separate Linux-only experiments. `make large-sim` builds a 40-frame IHX and map in `build/large` for standard MTU. `make jumbo-sim` builds a 7-frame image in `build/jumbo` for jumbo MTUs through 8178. Use the chosen directory for both installation and rollback.

For either experiment, `tools/check.py --full-ntb` and `tools/bench.py cdc_ncm --full-ntb` set TX to the advertised size only after checking both receive limits. This is a temporary setting on both network interfaces. The Linux hosts in the guest requested smaller receive blocks at probe, got a STALL and retained the full 61,440-byte receive buffers. They defaulted to 16,385-byte sends until explicitly changed. Both experiments require this driver behavior. Leave the standard build at 15 KiB for normal use.

### Restore V9b

```sh
sudo build/venv/bin/python -B tools/live.py "$reference" restore --build "$image"
```

The normal rollback restores legacy hooks and the 4 KiB primary allocation, then re-enumerates the original configuration and checks all 8,192 V9b bytes on both ends. A cold disconnect of **both ends together** also discards all RAM changes. USB reset alone does not reset the shared MCU.

To compare two prepared builds, use `switch --previous "$image" --build "$next"` in place of the restore action. Keep both directories. If only NTB sizes or the frame limit change in a single region of a compatible build, the installer commits that region once with interrupts masked. It first reads the staging buffer, writes only the bytes that differ and verifies the whole buffer before committing. Otherwise it restores the known preimage and installs the new build. Both paths verify the entire new patch. After success use the new directory for rollback.

If an operation was interrupted and EP0 still works, `recover --build "$image"` checks both ends against the exact sequence of known intermediate images before attempting restoration. It rejects a busy command, latched failure or unknown bytes. A staged command is never blindly replayed. Keep the matching IHX and map. If EP0 has stopped responding, do a physical cold disconnect. Do not try to solve that failure with NOR programming.

## Guest comparisons

These commands use the diskless test guest with its own Linux driver, simulated USB controllers and linked firmware. The physical cable can be disconnected. The timing tests use KVM and the mixed workloads also need iperf3 in `/usr/bin`.

```sh
make vm-test-latency
make vm-test-tuning TUNING_ORDER=both
```

With `TUNING_ORDER=both`, the test runs two guests in sequence and prints the log path before each boot. It saves both logs and the relevant CSVs in a new `build/tuning-*` directory. Each boot has a 100-second timeout. If the second test stops early, you can still pass the first log to `tools/report.py`. The `default` and `reverse` options run one guest and overwrite `build/guest.log`.

`vm-test-latency` saves `build/timers-10.log` and `build/timers-1.log`. Each includes four sets of 100 idle pings with the driver timer set to 400, 40, 0 and 400 µs. The guest verifies the timer flush counters on each port and then runs the full payload and reconnect checks.

`vm-test-tuning` compares the stock and adaptive timers in the same guest. Each policy gets 100 idle pings, 100 TCP requests per reply size and eight three-second tests. These cover 50/5, 250/25 and 1,000/100 Mbit/s, an unrestricted transfer with 250 Mbit/s in the opposite direction in each orientation, both one-way transfers, and simultaneous unlimited transfers. Set `TEST_KERNEL` to an installed release to repeat with another kernel. Save the log after each guest exits. Append `--csv` to the report command for individual measurements.

`cores` measures CPU use across the whole guest, including the bridge and traffic generators. `frm/NTB` divides total `tx_frames` by total `tx_ntbs` to show the mean number of frames sent per NCM block. `overhead%` gives the median share of NCM bytes used by framing and padding. The CSV records each run's `framing_pct` as 100 × `tx_overhead` / (`tx_bytes` + `tx_overhead`). `tx_byte_limit` counts times the next frame did not fit. `tx_timeouts` counts driver timer events, including callbacks that found nothing to send. These counters cover both directions and the warm-up. Early logs lack some columns.

To measure the first transfer after an idle gap, small datagrams or parallel IPv6 traffic, select a load below. Each example runs both orders.

```sh
make vm-test-tuning TUNING_ORDER=both TEST_LOAD=bursts
make vm-test-tuning TUNING_ORDER=both TEST_LOAD=followups TEST_DOWNLOAD_KIB=4096
make vm-test-tuning TUNING_ORDER=both TEST_LOAD=udp
make vm-test-tuning TUNING_ORDER=both TEST_LOAD=multi
make vm-test-tuning TUNING_ORDER=both TEST_LOAD=interactive
```

`bursts` runs the same sequence as `tools/check.py --bursts 20` in the forward direction. `udp` sends IPv4 datagrams with 128, 512 and 1,472 payload bytes at rates from 25 to 1,800 Mbit/s. It repeats two sizes in reverse. The report shows receiver jitter and counts missing datagrams separately from missed pings and interface drops. `multi` repeats the eight TCP loads on IPv6 with four foreground streams sharing the target rate. The independent return flow still uses a single connection.

`followups` tests how quickly short requests recover after a download. After 25 ms of quiet the client asks for a file, waits 0, 1, 3, 5, 8, 12 or 20 ms after the last byte, then asks for a 4 KiB reply on the same connection. It checks both payloads after timing the reply. Each pass shuffles the gaps in a reproducible order. The guest warms up twice and records 20 results per gap and timer. Use `TEST_DOWNLOAD_KIB=256`, `1024` or `4096` (default). The cable equivalent is `tools/check.py --followups 20 --download-kib 4096`, which also tests the other direction over IPv6.

The `p50_ms`, `p95_ms` and `p99_ms` columns time just the short request and reply. The report shows the preceding file size and transfer times separately. Compare the requested `gap_ms` with `gap_p50_ms`, the measured median gap. Scheduling can make the wait longer.

Check `combined_p95_ms` when faster downloads leave slower replies behind. The client adds each download time to its own follow-up time, excluding the actual pause, then takes the 95th percentile of those sums. Adding the two p95 values would pair delays that may have occurred on different requests.

`interactive` runs the eight TCP loads with `--reply-bytes 4096`. Each three-second measurement includes 120 timed requests alongside 240 pings. The test starts both programs before the transfer, releases the client after iperf3 warms up, and rejects either set of probes finishing outside the load window.

Use `TEST_REPLY_BYTES=64`, `4096` or `65536` with any iperf3 workload to measure a separate TCP reply every 20 ms. For example, these runs test a small reply during four IPv6 streams and a 4 KiB reply alongside UDP and return TCP. Keep the reply size the same across comparisons. At 64 KiB these replies alone add about 26 Mbit/s.

```sh
make vm-test-tuning TUNING_ORDER=both TEST_LOAD=multi TEST_REPLY_BYTES=64
make vm-test-tuning TUNING_ORDER=both TEST_LOAD=udp TEST_UDP_BUFFER=1048576 TEST_RETURN_MBPS=10 TEST_REPLY_BYTES=4096
```

Use `window` to compare TCP buffers while keeping adaptive batching on throughout. The guest runs the same interactive tests with the default TCP buffers and a 256 KiB request. Override the latter with `TEST_TCP_BUFFER` in bytes. The one-frame build has no adaptive timer, so use a batching profile here.

```sh
make vm-test-tuning TUNING_ORDER=both TEST_LOAD=window TEST_TCP_BUFFER=327680
```

To try larger UDP socket buffers in the guest, add `TEST_UDP_BUFFER=1048576` to `make vm-test-tuning TEST_LOAD=udp`. The two policies use identical buffer sizes. Check the `RX_buf` column for receive buffer errors.

Select another firmware with `TUNING_PROFILE`. For the 60 KiB builds the guest sets both transmit limits and selects MTU 1500 for `large` or 8178 for `jumbo`. The four- and two-frame profiles use MTUs 3750 and 7500 respectively with the stock limits. Override the MTU with `TEST_MTU` to compare firmware at the same packet size. The one-frame build runs only the stock timer because the first frame always fills the block.

```sh
make vm-test-tuning TUNING_PROFILE=large
cp build/guest.log build/large-default.log
make vm-test-tuning TUNING_PROFILE=jumbo
cp build/guest.log build/jumbo-default.log
make vm-test-tuning TUNING_PROFILE=mtu3750
cp build/guest.log build/mtu3750-default.log
make vm-test-tuning TUNING_PROFILE=mtu7500
cp build/guest.log build/mtu7500-default.log
make vm-test-tuning TEST_MTU=7500
cp build/guest.log build/ten-at-7500.log
make vm-test-tuning TUNING_PROFILE=latency TEST_MTU=7500
cp build/guest.log build/one-at-7500.log
python3 -B tools/report.py --tuning build/{mtu7500-default,ten-at-7500,one-at-7500}.log
```

Replace `build/compiler/usr/bin/s51` with `s51` for a system installation. To stress the one-frame build, use `TEST_QUEUES=1 python3 -B tests/vm.py build/compiler/usr/bin/s51 latency` after `make latency-sim`, then `python3 -B tools/report.py --queues build/guest.log`.

To include scheduling delays, use `make vm-test-tuning TEST_LOAD=busy`. It repeats `interactive` with the same 4 KiB replies while two processes inside the guest each work for 9 ms and sleep for 3 ms. They exit with the test and have a separate 60-second limit per policy. The report marks these rows `+CPU` and keeps them separate from the runs without background work.

For the four-frame queue test use `make vm-test-queues-mtu3750`. It saves `build/queue-3750-10.log` and `build/queue-3750-4.log`. For two frames use `make vm-test-queues-mtu7500`. It saves `build/queue-7500-10.log` and `build/queue-7500-2.log`.

Run `make vm-test-queues-fit` for the three largest MTUs above. It saves `build/queue-1512-10.log`, `build/queue-3812-4.log` and `build/queue-7648-2.log`. For these matching limits the test fails if any frame goes missing or Linux reports that the next packet did not fit during the stall. It also runs the ten-frame build at both larger MTUs and saves `build/queue-3812-10.log` and `build/queue-7648-10.log` for comparison. The `max_packed` column gives the highest number of full test frames seen in a single block. Linux reserves space for the entire advertised table, so increasing its entry count can leave room for fewer packets.

## Optional framing check before installation

The raw test only works with the original V9b configuration and its default 400-byte overlay. It claims the vendor bulk interface on both ends while checking their identities and the overlay. It verifies both byte content and transfer boundaries and never detaches a network driver. With the verified 8 KiB snapshot as `reference`:

```sh
make wire
dd if="$reference" of=build/overlay.bin bs=1 skip=4608 count=400 status=none
sudo build/wire build/overlay.bin 4 "$(cat /sys/bus/usb/devices/4-1/devnum)" \
    6 "$(cat /sys/bus/usb/devices/6-1/devnum)" "$(cat /sys/bus/usb/devices/4-1/serial)"
```

If framing fails, check endpoint state before another trial. The raw tester is independent of the namespace tests. Do not run these operations concurrently.
