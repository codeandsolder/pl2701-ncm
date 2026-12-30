"""Matched one-host TCP and paced UDP tests. JSON lines go to stdout."""
import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess as sp
import time

from fixture import PATHS, netdev, command, exclusive, isolated, ns, require


def emit(kind, **fields):
    print(json.dumps(dict(kind=kind, t=time.time(), **fields)), flush=True)


@contextmanager
def child(*args, output=sp.PIPE):
    proc = sp.Popen(args, stdout=output, text=True)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def latency(report):
    samples = [float(x) for x in re.findall(r"time[=<]([\d.]+) ms", report)]
    total = int(re.search(r"(\d+) packets transmitted", report)[1])
    require(samples, report)
    return dict(n=len(samples), lost=total-len(samples), mean=statistics.mean(samples),
                median=statistics.median(samples), p95=sorted(samples)[int(.95*(len(samples)-1))],
                max=max(samples))


def snapshot(names, ifaces):
    result = []
    for n, dev in zip(names, ifaces):
        link, = json.loads(command("ip", "-n", n, "-j", "-s", "link", "show", "dev", dev))
        stats = sp.run(ns(n, "ethtool", "-S", dev), text=True, capture_output=True, timeout=5).stdout
        ext = dict((k, int(v)) for k, v in re.findall(r"^\s+(\w+): (\d+)$", stats, re.M))
        result.append(dict(net=link["stats64"], driver=ext))
    return result


def cpu():
    line = Path("/proc/stat").read_text().splitlines()[0]
    ticks = [int(x) for x in line.split()[1:9]]
    return sum(ticks) - ticks[3] - ticks[4]


def trial(names, ifaces, direction, seconds, streams, udp_mbps=None, udp_length=None):
    a, b = names
    dst = "192.0.2.2"
    flag = dict(fwd=[], rev=["-R"], both=["--bidir"])[direction]
    if udp_mbps:
        flag.extend(["-u", "-b", str(udp_mbps*1_000_000//streams), "-l", str(udp_length),
                     "--pacing-timer", "100", "--dont-fragment"])
    before = snapshot(names, ifaces)
    with child(*ns(b, "iperf3", "-s", "-1", "-B", dst), output=sp.DEVNULL) as server:
        time.sleep(.15)
        start = time.monotonic()
        tick = cpu()
        with child(*ns(a, "iperf3", "-J", "-c", dst, "-t", str(seconds), "-O", "1",
                       "-P", str(streams), *flag)) as client:
            time.sleep(1.05)
            # Use a deadline on long tests. Inter-packet intervals accumulate
            # enough scheduling jitter to outlive a count-based ping.
            limit = ["-w", str(seconds)] if seconds >= 30 else ["-c", str(seconds * 20 - 2)]
            ping = command(*ns(a, "ping", "-n", *limit, "-i", ".05", "-W", "1", dst),
                           timeout=seconds+3)
            out = client.communicate(timeout=10)[0]
            require(client.returncode == 0, out)
            server.wait(timeout=5)
        active = (cpu()-tick) / os.sysconf("SC_CLK_TCK") / (time.monotonic()-start)
    report = json.loads(out)
    require("end" in report and "error" not in report, out)
    end = report["end"]
    rx = [v for k, v in end.items() if k.startswith("sum_received")]
    tx = [v for k, v in end.items() if k.startswith("sum_sent")]
    require(len(rx) == len(tx) == (2 if direction == "both" else 1), str(list(end)))
    emit("test", direction=direction, streams=streams,
         gbps=sum(v["bits_per_second"] for v in rx) / 1e9,
         retrans=None if udp_mbps else sum(v["retransmits"] for v in tx), rtt=latency(ping),
         busy_cores=active, summary=end, before=before, after=snapshot(names, ifaces),
         intervals=report["intervals"])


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


@contextmanager
def tuning(opt):
    with ExitStack() as stack:
        if opt.driver == "cdc_ncm":
            bases = [Path("/sys/class/net") / netdev(path, opt.driver)[0] / "cdc_ncm" for path in PATHS]
            if opt.full_ntb:
                stack.enter_context(full_blocks(bases))
            for path, base in zip(PATHS, bases, strict=True):
                for key in ("tx_timer_usecs", "min_tx_pkt"):
                    value = getattr(opt, key)
                    if value is not None:
                        attr = base / key
                        old = attr.read_text()
                        attr.write_text(str(value))
                        stack.callback(attr.write_text, old)
                        require(int(attr.read_text()) == value, f"setting {key} failed")
                emit("profile", port=path, values={p.name: p.read_text().strip() for p in base.iterdir()})
        yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("driver", choices=["rndis_host", "cdc_ncm", "veth"],
                        help="veth is a software-only harness self-test")
    parser.add_argument("--tx-timer-usecs", type=int)
    parser.add_argument("--min-tx-pkt", type=int)
    parser.add_argument("--full-ntb", action="store_true", help="use both verified receive limits for TX")
    parser.add_argument("--mtu", type=int, default=1500)
    parser.add_argument("--seconds", type=int, default=6)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--streams", type=int, default=1)
    parser.add_argument("--udp-mbps", type=int, help="UDP offered Mbit/s per direction across all streams")
    parser.add_argument("--udp-length", type=int, help="UDP payload bytes, default is MTU minus 28")
    parser.add_argument("--directions", nargs="+", choices=("fwd", "rev", "both"),
                        default=["fwd", "rev", "both"])
    opt = parser.parse_args()
    require(opt.seconds >= 1 and opt.streams > 0 and opt.repeat > 0, "positive counts needed")
    require(1280 <= opt.mtu <= 8178, "expected MTU between 1280 and 8178")
    if opt.udp_mbps is not None:
        if opt.udp_length is None:
            opt.udp_length = opt.mtu-28
        require(16 <= opt.udp_length <= opt.mtu-28 and opt.udp_mbps*1_000_000 >= opt.streams,
                "expected a positive UDP rate and an unfragmented payload")
    else:
        require(opt.udp_length is None, "--udp-length requires --udp-mbps")
    require(opt.driver == "cdc_ncm" or (opt.tx_timer_usecs is None and opt.min_tx_pkt is None and not opt.full_ntb),
            "NCM tuning options require cdc_ncm")
    os.environ["LC_ALL"] = "C"
    if opt.driver == "veth":
        from autolink import virtual_pair
        ports = virtual_pair(opt.mtu)
    else:
        ports = isolated(opt.driver, opt.mtu)
    with tuning(opt), ports as (names, ifaces):
        a, b = names
        emit("fixture", args=vars(opt), kernel=platform.release(), ifaces=ifaces,
             iperf=command("iperf3", "-v").splitlines()[0],
             links=[command("ip", "-n", n, "-br", "link") for n in names])
        command(*ns(b, "ping", "-6", "-n", "-c", "4", "-i", ".1", "-W", "1", "fd27:1::1"))
        emit("idle", rtt=latency(command(*ns(a, "ping", "-n", "-c", "20", "-i", ".05",
                                             "-W", "1", "192.0.2.2"))))
        for i in range(opt.repeat):
            order = opt.directions[i % len(opt.directions):] + opt.directions[:i % len(opt.directions)]
            for direction in order:
                trial(names, ifaces, direction, opt.seconds, opt.streams, opt.udp_mbps, opt.udp_length)


if __name__ == "__main__":
    with exclusive():
        main()
