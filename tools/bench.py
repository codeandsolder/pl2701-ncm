"""One-way, asymmetric and duplex TCP or paced UDP tests on a cable pair."""
import argparse
from contextlib import ExitStack, contextmanager
import json
import math
import os
from pathlib import Path
import platform
import re
import select
import shutil
import statistics
import subprocess as sp
import sys
import time

from fixture import PATHS, netdev, command, exclusive, isolated, ns, require

# (direction, foreground Mbit/s, opposite Mbit/s). None means unlimited
# for the foreground and no independent stream in the other direction.
MIXED = (("fwd", 50, 5), ("fwd", 250, 25), ("fwd", 1000, 100),
         ("fwd", None, 250), ("rev", None, 250),
         ("fwd", None, None), ("rev", None, None), ("both", None, None))

# Direction, offered Mbit/s and UDP payload bytes.
DATAGRAMS = (("fwd", 25, 128), ("fwd", 100, 128), ("fwd", 250, 512),
             ("fwd", 500, 1472), ("fwd", 1250, 1472), ("fwd", 1800, 1472),
             ("rev", 100, 128), ("rev", 1250, 1472))
REPLIES = (64, 4096, 65536)
REQUEST_MS = 20

# Guest queue tests use the same burst size for each pair of MTUs.
# Each entry gives the transfer size, frame caps (stress case first)
# and number of numbered frames offered per burst.
QUEUE_CASES = {
    1500: (15360, (12, 10, 1), 512),
    1512: (15360, (12, 10), 512),
    3750: (15360, (10, 4), 256),
    3812: (15360, (10, 4), 256),
    7500: (15360, (10, 2), 128),
    7648: (15360, (10, 2), 128),
    8178: (61440, (40, 7), 128),
}


def workload_fields(options):
    if options.get("datagrams") or options.get("udp_mbps"):
        return "udp_mbps", "udp_length"
    return "tcp_mbps", "return_mbps"


def workload_round(options, index):
    """Keep the order identical for both halves of a timer comparison."""
    if options.get("mixed") or options.get("datagrams"):
        cases = MIXED
        if options.get("datagrams"):
            maximum = options["mtu"] - (48 if options.get("ipv6") else 28)
            cases = [(d, rate, min(size, maximum)) for d, rate, size in DATAGRAMS]
        yield from reversed(cases) if index % 2 else cases
    else:
        directions = options["directions"]
        rate, param = workload_fields(options)
        start = index % len(directions)
        for direction in directions[start:] + directions[:start]:
            yield direction, options.get(rate), options.get(param)


def workloads(options):
    for i in range(options["repeat"]):
        yield from workload_round(options, i)


def comparisons(repeat):
    for i in range(repeat):
        first = bool(i % 2)
        yield i+1, first
        yield i+1, not first


def emit(kind, **fields):
    print(json.dumps(dict(kind=kind, t=time.time(), **fields)), flush=True)


@contextmanager
def child(*args, output=sp.PIPE, stdin=None):
    proc = sp.Popen(args, stdin=stdin, stdout=output, text=True)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def timings(values, lost=0):
    samples = sorted(values)
    require(samples and lost >= 0, "missing or duplicate samples")
    return dict(n=len(samples), lost=lost, mean=statistics.mean(samples),
                median=statistics.median(samples), p95=samples[math.ceil(.95*len(samples))-1],
                p99=samples[math.ceil(.99*len(samples))-1], max=samples[-1])


def latency(report):
    samples = [float(x) for x in re.findall(r"time[=<]([\d.]+) ms", report)]
    count = re.search(r"(\d+) packets transmitted", report)
    require(count and samples and "DUP!" not in report, report)
    return timings(samples, int(count[1])-len(samples))


def sample_count(interval_ms, seconds=None):
    # Leave room for setup, scheduler jitter and the last reply. A hard
    # ping deadline alone can count the final in-flight packet as lost.
    return (800 * seconds if seconds else 1000) // interval_ms


def ping_samples(name, dst, interval_ms, seconds=None):
    count = sample_count(interval_ms, seconds)
    output = command(*ns(name, "ping", "-n", "-c", str(count), "-i", str(interval_ms/1000),
                         "-W", ".2", dst), timeout=(seconds or 1)+2)
    result = latency(output)
    require(result["n"] + result["lost"] == count, "short ping run")
    return result


def snapshot(names, ifaces, queues=False):
    result = []
    for n, dev in zip(names, ifaces, strict=True):
        link, = json.loads(command("ip", "-n", n, "-j", "-s", "link", "show", "dev", dev))
        # RNDIS may have no extended statistics. link_counters checks the
        # required driver fields when the interface is running NCM.
        stats = sp.run(ns(n, "ethtool", "-S", dev), text=True, capture_output=True, timeout=5, check=False).stdout
        ext = dict((k, int(v)) for k, v in re.findall(r"^\s+(\w+): (\d+)$", stats, re.M))
        item = dict(net=link["stats64"], driver=ext, qdisc=link["qdisc"])
        if queues:
            data = command(*ns(n, "tc", "-s", "-j", "qdisc", "show", "dev", dev))
            root, = [q for q in json.loads(data) if q.get("root")]
            require(root["kind"] == item["qdisc"], "queue changed while reading counters")
            item["qdisc_drops"] = root["drops"]
        result.append(item)
    return result


def queue_drops(before, after):
    """Linux can discard packets in the scheduler before the driver sees them."""
    if not any("qdisc_drops" in side for side in before + after):
        return None
    require(all("qdisc_drops" in side for side in before + after), "missing queue counter")
    drops = [b["qdisc_drops"] - a["qdisc_drops"] for a, b in zip(before, after, strict=True)]
    require(min(drops) >= 0, "queue counter reset")
    return sum(drops)


NCM_COUNTERS = dict(tx_ntbs="tx_ntbs", tx_overhead="tx_overhead",
                    tx_byte_limit="tx_reason_ntb_full", tx_frame_limit="tx_reason_max_datagram",
                    tx_timeouts="tx_reason_timeout")


def side_counters(direction, start, end, ncm):
    def delta(section, key):
        change = end["net"][section][key] - start["net"][section][key]
        require(change >= 0, f"{direction} {section} {key} counter reset")
        return change

    values = dict(tx_drops=delta("tx", "dropped"), rx_drops=delta("rx", "dropped"),
                  errors=delta("tx", "errors")+delta("rx", "errors"), tx_bytes=delta("tx", "bytes"))
    if ncm:
        values["tx_frames"] = delta("tx", "packets")
        for label, key in NCM_COUNTERS.items():
            require(key in start["driver"] and key in end["driver"], f"missing NCM counter {key}")
            change = end["driver"][key] - start["driver"][key]
            require(change >= 0, f"{direction} {key} counter reset")
            values[label] = change
    return values


def link_counters(before, after, *, ncm):
    """Keep the two USB send queues separate, including the ACK path."""
    require(len(before) == len(after) == 2, "missing interface counters")
    totals = {}
    senders = {}
    for direction, start, end in zip(("fwd", "rev"), before, after, strict=True):
        for key, value in side_counters(direction, start, end, ncm).items():
            totals[key] = totals.get(key, 0) + value
            if ncm and key.startswith("tx_"):
                senders[f"{direction}_{key}"] = value
    totals["qdisc_drops"] = queue_drops(before, after)
    return totals | senders


def udp_stats(text, ipv6):
    """Distinguish host socket pressure from Ethernet drops and IP fragmentation."""
    if ipv6:
        fields = {k.replace("6", "", 1): int(v) for k, v in (line.split() for line in text.splitlines())
                  if k.startswith(("Ip6", "Udp6"))}
    else:
        lines = [line.split() for line in text.splitlines() if line.startswith(("Ip:", "Udp:"))]
        fields = {}
        for header, counts in zip(lines[::2], lines[1::2], strict=True):
            require(header[0] == counts[0], "invalid kernel UDP counters")
            for name, value in zip(header[1:], counts[1:], strict=True):
                fields[header[0][:-1] + name] = int(value)
    return dict(ip_fragments=fields["IpFragCreates"], udp_in_errors=fields["UdpInErrors"],
                udp_rcvbuf_errors=fields["UdpRcvbufErrors"], udp_sndbuf_errors=fields["UdpSndbufErrors"],
                udp_checksum_errors=fields["UdpInCsumErrors"])


def udp_counters(names, ipv6):
    path = "/proc/net/snmp6" if ipv6 else "/proc/net/snmp"
    ports = [udp_stats(command(*ns(name, "cat", path)), ipv6) for name in names]
    return {key: sum(p[key] for p in ports) for key in ports[0]}


def socket_sizes(start, requested, protocol):
    """Keep the request distinct from the sizes reported on the iperf3 client."""
    send, receive = start["sndbuf_actual"], start["rcvbuf_actual"]
    require(start["sock_bufsize"] == requested and min(send, receive) >= max(1, requested),
            "test sockets did not accept the requested buffer")
    return {f"{protocol}_buffer_bytes": requested, f"{protocol}_client_sndbuf": send,
            f"{protocol}_client_rcvbuf": receive}


def cpu():
    line = Path("/proc/stat").read_text().splitlines()[0]
    ticks = [int(x) for x in line.split()[1:9]]
    return sum(ticks) - ticks[3] - ticks[4]


@contextmanager
def iperf(names, dst, port, direction, seconds, streams, flags):
    a, b = names
    mode = dict(fwd=[], rev=["-R"], both=["--bidir"])[direction]
    with child(*ns(b, "iperf3", "-s", "-1", "-B", dst, "-p", port), output=sp.DEVNULL) as server:
        time.sleep(.15)
        require(server.poll() is None, "iperf3 server failed to start")
        with child(*ns(a, "iperf3", "-J", "-c", dst, "-p", port, "-t", str(seconds),
                       "-O", "1", "-P", str(streams), *mode, *flags)) as client:
            yield client
        require(server.wait(timeout=5) == 0, "iperf3 server failed")


def finish(client, timeout):
    out = client.communicate(timeout=timeout)[0]
    require(client.returncode == 0, out)
    report = json.loads(out)
    require("end" in report and "error" not in report, out)
    return report


def tcp_pacing(mbps, streams):
    # Smaller writes avoid 128 KiB bursts at low target rates.
    return ["-b", str(mbps*1_000_000//streams), "-l", "8192"]


def udp_rate(mbps, streams, burst):
    """Keep the per-direction bitrate constant as the send group changes."""
    rate = mbps*1_000_000//streams
    require(rate > 0 and 1 <= burst <= 1000, "invalid UDP rate or burst size")
    return str(rate) if burst == 1 else f"{rate}/{burst}"


def receivers(summary, direction, seconds):
    """Use one common receiver window, including both halves of a duplex run."""
    # iperf3 gives the UDP and TCP "sender" fields different meanings.
    # Its receiver counters have consistent keys in both protocols.
    directions = ("fwd", "rev") if direction == "both" else (direction,)
    keys = ("sum_received", "sum_received_bidir_reverse")
    rx = [summary[k] for k in keys if k in summary]
    require(len(rx) == len(directions) and keys[0] in summary, "missing receiver")
    require(all(abs(s["seconds"] - seconds) < .1 for s in rx), "check measurement window")
    return dict(zip(directions, rx, strict=True)), max(s["seconds"] for s in rx)


def stream_rates(summary, rx, seconds, streams):
    """Keep the slowest and fastest TCP receivers visible in parallel tests."""
    if streams == 1:
        return {}
    out = {}
    parts = [s["receiver"] for s in summary["streams"]]
    require(len(parts) == len(rx)*streams, "missing TCP stream")
    for direction, total in rx.items():
        # iperf3 marks streams sent by the client as sender on both ends.
        sizes = [p["bytes"] for p in parts if p["sender"] == (direction == "fwd")]
        require(len(sizes) == streams and min(sizes) >= 0 and sum(sizes) == total["bytes"],
                "inconsistent per-stream receiver totals")
        for key, amount in (("slowest", min(sizes)), ("fastest", max(sizes))):
            out[f"{direction}_{key}_mbps"] = round(8e-6*amount/seconds, 3)
    return out


def ready_peer(proc):
    require(select.select([proc.stdout], [], [], 5)[0] and proc.stdout.readline().strip() == "ready",
            "request peer failed to start")


@contextmanager
def responder(src, dst, ip, *options):
    """Keep the request server in the far namespace until the client finishes."""
    script = str(Path(__file__).resolve().with_name("check.py"))
    with child(*ns(dst, sys.executable, "-B", script, "respond", ip, *options)) as server:
        ready_peer(server)
        yield ns(src, sys.executable, "-B", script, "request", ip, *options)
        require(server.wait(timeout=5) == 0, "request server failed")


def trial(names, ifaces, dst, direction, opt):
    flags = []
    protocol = "udp" if opt.udp_mbps else "tcp"
    window = getattr(opt, protocol + "_buffer_bytes", 0)
    buffers = ["-w", str(window)] if window else []
    if opt.udp_mbps:
        initial = udp_counters(names, opt.ipv6)
        rate = udp_rate(opt.udp_mbps, opt.streams, getattr(opt, "udp_burst", 1))
        flags = ["-u", "-b", rate, "-l", str(opt.udp_length),
                 "--pacing-timer", "100"]
        if not opt.ipv6:
            flags.append("--dont-fragment")
    elif opt.tcp_mbps:
        flags = tcp_pacing(opt.tcp_mbps, opt.streams)
    queues = shutil.which("tc") is not None
    before = snapshot(names, ifaces, queues)
    background = None
    replies = {}
    size = getattr(opt, "reply_bytes", None)
    with ExitStack() as stack:
        if size:
            count = sample_count(REQUEST_MS, opt.seconds)
            probe = stack.enter_context(responder(*names, dst, str(count), "--probe", str(size)))
            # Start Python and establish the connection before loading the
            # CPUs. Release the warm-up requests inside the measured window.
            requests = stack.enter_context(child(*probe, "--sync", stdin=sp.PIPE))
            ready_peer(requests)
        start = time.monotonic()
        tick = cpu()
        if opt.return_mbps:
            # Run an independent, paced stream around the entire foreground
            # measurement, with half a second of margin at each end.
            reverse = "rev" if direction == "fwd" else "fwd"
            # The return connection is always TCP. A UDP buffer request
            # only applies to the foreground datagram sockets.
            paced = tcp_pacing(opt.return_mbps, 1) + ([] if opt.udp_mbps else buffers)
            other = stack.enter_context(iperf(names, dst, "5202", reverse, opt.seconds+1, 1, paced))
            time.sleep(.35)
        client = stack.enter_context(iperf(names, dst, "5201", direction, opt.seconds, opt.streams, flags + buffers))
        end_time = time.monotonic() + opt.seconds + 1
        time.sleep(1.05)
        if size:
            requests.stdin.write("go\n")
            requests.stdin.flush()
        rtt = ping_samples(names[0], dst, opt.ping_ms, opt.seconds)
        ping_end = time.monotonic()
        if size:
            samples = requests.communicate(timeout=max(0, end_time-time.monotonic())+1)[0]
            require(requests.returncode == 0, "loaded request test failed")
            row = json.loads(samples)
            stats = row["ms"]
            scheduled = row["scheduled_ms"]
            require(row["reply_bytes"] == size and row["interval_ms"] == REQUEST_MS and
                    stats["n"] == scheduled["n"] == count and stats["lost"] == scheduled["lost"] == 0,
                    "incomplete loaded request test")
            replies = dict(probe_bytes=size, probe_samples=count, probe_late=row["late"],
                           probe_median_ms=round(stats["median"], 6), probe_p95_ms=round(stats["p95"], 6),
                           probe_p99_ms=round(stats["p99"], 6), probe_deadline_misses=row["deadline_misses"],
                           probe_scheduled_p95_ms=round(scheduled["p95"], 6),
                           probe_scheduled_p99_ms=round(scheduled["p99"], 6))
        remaining = end_time - time.monotonic()
        report = finish(client, timeout=max(0, remaining)+5)
        require(remaining > 0, f"latency probes overran iperf3 by {-remaining:.3f} s "
                f"(ping ended {ping_end-end_time:+.3f} s from deadline, {rtt['lost']} pings lost, "
                f"{replies.get('probe_late', 0)} late TCP requests)")
        if opt.return_mbps:
            require(other.poll() is None, "return stream ended before the foreground")
            background = finish(other, timeout=5)
            socket_sizes(background["start"], 0 if opt.udp_mbps else window, "tcp")
        active = (cpu()-tick) / os.sysconf("SC_CLK_TCK") / (time.monotonic()-start)
    end = report["end"]
    rx, seconds = receivers(end, direction, opt.seconds)
    tx = [v for k, v in end.items() if k.startswith("sum_sent")]
    require(len(rx) == len(tx) == (2 if direction == "both" else 1), str(list(end)))
    udp = {}
    sizes = socket_sizes(report["start"], window, protocol)
    if opt.udp_mbps:
        final = udp_counters(names, opt.ipv6)
        udp = {k: v - initial[k] for k, v in final.items()}
        require(min(udp.values()) >= 0, "UDP counters reset during test")
    return dict(direction=direction, streams=opt.streams,
                gbps=8e-9*sum(v["bytes"] for v in rx.values())/seconds,
                retrans=None if opt.udp_mbps else sum(v["retransmits"] for v in tx), rtt=rtt,
                background=background, **replies, udp_counters=udp, **{protocol + "_socket": sizes},
                busy_cores=active, summary=end, before=before,
                after=snapshot(names, ifaces, queues), intervals=report["intervals"])


@contextmanager
def full_blocks(bases):
    """Only enable large OUT blocks if both hosts already accept the full size."""
    sizes = {int((d / key).read_text()) for d in bases
             for key in ("dwNtbInMaxSize", "dwNtbOutMaxSize", "rx_max")}
    require(len(bases) == 2 and len(sizes) == 1, "mismatched NTB capacities")
    limit, = sizes
    require(2048 <= limit <= 65535, "NTB16 size outside supported range")
    with ExitStack() as stack:
        for directory in bases:
            maximum = directory / "tx_max"
            original = maximum.read_text()
            if int(original) == limit:
                continue
            # The driver recomputes min_tx_pkt whenever tx_max changes.
            threshold = directory / "min_tx_pkt"
            stack.callback(threshold.write_text, threshold.read_text())
            stack.callback(maximum.write_text, original)
            maximum.write_text(str(limit))
            require(int(maximum.read_text()) == limit, "setting tx_max failed")
        yield


def tuning_arguments(parser):
    timer = parser.add_mutually_exclusive_group()
    timer.add_argument("--tx-timer-usecs", type=int)
    timer.add_argument("--adaptive", action="store_true", help="adapt the timer independently on each transmitter")
    timer.add_argument("--compare-adaptive", action="store_true",
                       help="compare the current and adaptive timers, alternating which runs first on each repeat")
    parser.add_argument("--min-tx-pkt", type=int)
    parser.add_argument("--full-ntb", action="store_true", help="use both verified receive limits for TX")
    parser.add_argument("--bql-bytes", type=int, help="cap Linux byte queue limits on both transmitters")
    parser.add_argument("--qdisc", choices=("fq", "fq_codel"), help="scheduler inside the test namespaces")


@contextmanager
def queue_cap(directory, limit):
    maximum = directory / "limit_max"
    old = maximum.read_text()
    require(0 < limit <= int(old) and int((directory / "limit_min").read_text()) <= limit,
            "BQL cap must be within the existing queue limits")
    try:
        maximum.write_text(str(limit))
        require(int(maximum.read_text()) == limit, "setting BQL cap failed")
        yield
    finally:
        maximum.write_text(old)


@contextmanager
def tuning(opt):
    adaptive = opt.adaptive or getattr(opt, "compare_adaptive", False)
    requested = opt.full_ntb or adaptive or any(value is not None for value in
                                               (opt.tx_timer_usecs, opt.min_tx_pkt, opt.bql_bytes))
    require(not requested or opt.driver == "cdc_ncm", "NCM tuning options require cdc_ncm")
    if opt.tx_timer_usecs is not None:
        require(opt.tx_timer_usecs == 0 or 5 <= opt.tx_timer_usecs <= (2**32-1)//1000,
                "expected zero or a timer between 5 and 4294967 µs")
    if opt.min_tx_pkt is not None:
        require(0 <= opt.min_tx_pkt <= 65535, "expected a padding threshold between 0 and 65535 bytes")
    with ExitStack() as stack:
        if opt.driver == "cdc_ncm":
            from tune import check_batch_size
            bases = [Path("/sys/class/net") / netdev(path, opt.driver)[0] / "cdc_ncm" for path in PATHS]
            if opt.full_ntb:
                stack.enter_context(full_blocks(bases))
            for path, base in zip(PATHS, bases, strict=True):
                for key in ("tx_timer_usecs", "min_tx_pkt"):
                    value = getattr(opt, key)
                    if value is not None:
                        attr = base / key
                        old = attr.read_text()
                        # A signal can arrive after the kernel accepted
                        # the write but before write_text returns.
                        stack.callback(attr.write_text, old)
                        attr.write_text(str(value))
                        require(int(attr.read_text()) == value, f"setting {key} failed")
                if opt.bql_bytes is not None:
                    queue = base.parent / "queues/tx-0/byte_queue_limits"
                    stack.enter_context(queue_cap(queue, opt.bql_bytes))
                settings = {p.name: p.read_text().strip() for p in base.iterdir()}
                require(not adaptive or int(settings["wNtbOutMaxDatagrams"]) > 1,
                        "single-frame firmware already sends immediately")
                if path == PATHS[0] and (adaptive or int(settings["tx_timer_usecs"])):
                    check_batch_size(opt.mtu, int(settings["tx_max"]), int(settings["wNtbOutMaxDatagrams"]),
                                     int(settings["dwNtbOutMaxSize"]))
                emit("profile", port=path, values=settings)
        yield


def configure_queues(names, ifaces, opt):
    for name, iface in zip(names, ifaces, strict=True):
        if opt.bql_bytes is not None:
            path = f"/sys/class/net/{iface}/queues/tx-0/byte_queue_limits/limit_max"
            require(int(command(*ns(name, "cat", path))) == opt.bql_bytes, "BQL cap lost on move")
        if opt.qdisc:
            command(*ns(name, "tc", "qdisc", "replace", "dev", iface, "root", opt.qdisc))


@contextmanager
def adaptive_timer(name, iface):
    helper = Path(__file__).resolve().with_name("tune.py")
    with child(*ns(name, sys.executable, "-B", str(helper), iface, "--managed"), stdin=sp.PIPE) as proc:
        ready = complete = False
        try:
            ready = bool(select.select([proc.stdout], [], [], 5)[0]) and proc.stdout.readline().strip() == "ready"
            require(ready, f"{iface} timer helper failed to start")
            yield
            # A separately interrupted helper can exit successfully and
            # restore the timer while traffic is still running.
            require(proc.poll() is None, f"{name}/{iface} timer helper stopped during the test")
            complete = True
        finally:
            result = proc.communicate(timeout=3)[0]
            if ready:
                require(proc.returncode == 0, f"{iface} timer helper failed")
                stats = json.loads(result)
                require(stats["original_us"] == stats["restored_us"], f"{iface} timer changed externally")
                if complete:
                    emit("adaptive", namespace=name, iface=iface, **stats)


@contextmanager
def test_link(opt):
    if opt.driver == "veth":
        from autolink import virtual_pair
        ports = virtual_pair(opt.mtu)
    else:
        ports = isolated(opt.driver, opt.mtu)
    with exclusive(), tuning(opt), ports as (names, ifaces), ExitStack() as stack:
        configure_queues(names, ifaces, opt)
        if opt.adaptive:
            for name, iface in zip(names, ifaces, strict=True):
                stack.enter_context(adaptive_timer(name, iface))
        yield names, ifaces


def compare_timers(names, ifaces, repeat, run):
    """Run each pair on the same connection and restore both timers between passes."""
    for pair, adaptive in comparisons(repeat):
        emit("phase", pair=pair, adaptive=adaptive)
        with ExitStack() as stack:
            if adaptive:
                for name, iface in zip(names, ifaces, strict=True):
                    stack.enter_context(adaptive_timer(name, iface))
            run(pair-1)


def measure(names, ifaces, dst, opt):
    def run(cases):
        emit("idle", rtt=ping_samples(names[0], dst, opt.ping_ms))
        for direction, rate, param in cases:
            fields = dict(zip(workload_fields(vars(opt)), (rate, param), strict=True))
            args = argparse.Namespace(**(vars(opt) | fields))
            emit("test", **fields, **trial(names, ifaces, dst, direction, args))

    if not opt.compare_adaptive:
        run(workloads(vars(opt)))
        return
    compare_timers(names, ifaces, opt.repeat, lambda index: run(workload_round(vars(opt), index)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("driver", choices=["rndis_host", "cdc_ncm", "veth"],
                        help="veth is a software-only harness self-test")
    tuning_arguments(parser)
    parser.add_argument("--mtu", type=int, default=1500)
    parser.add_argument("--seconds", type=int, default=6)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--streams", type=int, default=1)
    parser.add_argument("--ipv6", action="store_true", help="use IPv6 for data and latency probes")
    parser.add_argument("--ping-ms", type=int, default=10, help="ICMP sampling interval, 5..50 ms")
    parser.add_argument("--reply-bytes", type=int, choices=REPLIES,
                        help="also time checked TCP replies every 20 ms during the load")
    parser.add_argument("--return-mbps", type=int, help="paced TCP in the opposite direction during fwd/rev")
    rates = parser.add_mutually_exclusive_group()
    rates.add_argument("--mixed", action="store_true", help="run the eight TCP workloads from vm-test-tuning")
    rates.add_argument("--datagrams", action="store_true", help="run eight paced UDP tests with different payloads")
    rates.add_argument("--tcp-mbps", type=int, help="pace TCP to this many Mbit/s per direction, total across streams")
    rates.add_argument("--udp-mbps", type=int, help="UDP offered Mbit/s per direction across all streams")
    parser.add_argument("--udp-length", type=int, help="payload bytes, default is MTU minus IP and UDP headers")
    parser.add_argument("--udp-burst", type=int, default=1,
                        help="send UDP in groups of this many packets per stream at the same target rate")
    parser.add_argument("--udp-buffer-bytes", type=int, default=0,
                        help="iperf3 UDP send and receive buffer request per socket, zero for OS defaults")
    parser.add_argument("--tcp-buffer-bytes", type=int, default=0,
                        help="iperf3 TCP send and receive buffer request per socket, zero for OS defaults")
    parser.add_argument("--directions", nargs="+", choices=("fwd", "rev", "both"))
    opt = parser.parse_args()
    if opt.mixed or opt.datagrams:
        require(opt.directions is None, "the selected suite sets its own directions")
        require(not opt.mixed or opt.return_mbps is None, "--mixed sets its own return rates")
    elif opt.directions is None:
        opt.directions = ["fwd", "rev"] if opt.return_mbps else ["fwd", "rev", "both"]
    require(opt.seconds >= 1 and opt.streams > 0 and opt.repeat > 0, "positive counts needed")
    require(5 <= opt.ping_ms <= 50, "expected ping interval from 5 to 50 ms")
    if opt.return_mbps is not None:
        require(opt.return_mbps > 0 and "both" not in (opt.directions or ()),
                "--return-mbps needs a positive rate and a one-way foreground")
    if opt.tcp_mbps is not None:
        require(opt.tcp_mbps*1_000_000 >= opt.streams, "positive per-stream TCP rate needed")
    require(1280 <= opt.mtu <= 8178, "expected MTU between 1280 and 8178")
    require(opt.udp_burst == 1 or (1 < opt.udp_burst <= 1000 and (opt.udp_mbps or opt.datagrams)),
            "--udp-burst needs 1..1000 packets and a UDP workload")
    require(not opt.udp_buffer_bytes or (opt.udp_buffer_bytes > 0 and (opt.udp_mbps or opt.datagrams)),
            "--udp-buffer-bytes needs a positive size and a UDP workload")
    require(not opt.tcp_buffer_bytes or (opt.tcp_buffer_bytes > 0 and not (opt.udp_mbps or opt.datagrams)),
            "--tcp-buffer-bytes needs a positive size and a TCP workload")
    if opt.datagrams:
        require(all(rate*1_000_000 >= opt.streams for _, rate, _ in DATAGRAMS),
                "positive per-stream UDP rate needed")
    if opt.udp_mbps is not None:
        maximum = opt.mtu - (48 if opt.ipv6 else 28)
        if opt.udp_length is None:
            opt.udp_length = maximum
        require(16 <= opt.udp_length <= maximum and opt.udp_mbps*1_000_000 >= opt.streams,
                "expected a positive UDP rate and an unfragmented payload")
    else:
        require(opt.udp_length is None, "--udp-length requires --udp-mbps")
    os.environ["LC_ALL"] = "C"
    with test_link(opt) as (names, ifaces):
        emit("fixture", args=vars(opt), kernel=platform.release(), namespaces=names, ifaces=ifaces,
             iperf=command("iperf3", "-v").splitlines()[0],
             links=[command("ip", "-n", n, "-br", "link") for n in names])
        command(*ns(names[1], "ping", "-6", "-n", "-c", "4", "-i", ".1", "-W", "1", "fd27:1::1"))
        dst = "fd27:1::2" if opt.ipv6 else "192.0.2.2"
        measure(names, ifaces, dst, opt)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError) as exc:
        sys.exit(f"Benchmark failed. {exc}")
