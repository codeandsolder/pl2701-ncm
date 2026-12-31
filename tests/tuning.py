"""Compare Linux batching policies inside the diskless USB/IP guest."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from bench import adaptive_timer, child, link_counters, ping_samples, receivers, stream_rates, trial, workloads
from check import request_test
from fixture import command, ns, require

# Inside the two-vCPU guest only. Use a fixed duty cycle and an independent
# deadline in addition to the parent process's cleanup.
CPU_LOAD = """import time
end = time.monotonic() + 60
while time.monotonic() < end:
    limit = time.monotonic() + .009
    while time.monotonic() < limit:
        pass
    time.sleep(.003)
"""


def metrics(result, opt):
    direction = result["direction"]
    rx, seconds = receivers(result["summary"], direction, opt.seconds)
    rates = {d: round(8e-6*v["bytes"]/seconds, 3) for d, v in rx.items()}
    require(all(v > 0 for v in rates.values()), "missing payload")
    other = result["background"]
    retries = result["retrans"]
    back = None
    if other:
        receiver = other["end"]["sum_received"]
        require(abs(receiver["seconds"] - opt.seconds - 1) < .1 and receiver["bytes"] > 0,
                "incomplete return flow")
        back = round(8e-6*receiver["bytes"]/receiver["seconds"], 3)
        # A UDP foreground has no TCP retransmission counter of its own.
        retries = (retries or 0) + other["end"]["sum_sent"]["retransmits"]
    rtt = result["rtt"]
    udp = result["summary"]["sum_received"] if opt.udp_mbps else {}
    return dict(direction=direction, streams=opt.streams, ip_version=6 if opt.ipv6 else 4,
                target=opt.udp_mbps or opt.tcp_mbps, return_target=opt.return_mbps,
                mbps=round(result["gbps"]*1000, 3), return_mbps=back,
                fwd_mbps=rates.get("fwd"), rev_mbps=rates.get("rev"),
                **({} if udp else stream_rates(result["summary"], rx, seconds, opt.streams)),
                median_ms=round(rtt["median"], 4), p95_ms=rtt["p95"], p99_ms=rtt["p99"],
                samples=rtt["n"], lost=rtt["lost"], retransmits=retries,
                **link_counters(result["before"], result["after"], ncm=True), udp_length=opt.udp_length,
                udp_packets=udp.get("packets"), udp_lost=udp.get("lost_packets"),
                **({"udp_jitter_ms": round(udp["jitter_ms"], 6), "udp_burst": opt.udp_burst,
                    **result["udp_counters"], **result["udp_socket"]} if udp else {}),
                **{k: v for k, v in result.items() if k.startswith("probe_")},
                busy_cores=round(result["busy_cores"], 3))


def compare(names, ifaces, limits):
    require(Path("/run/firmware-test-guest").read_text().strip() == "pl2701", "test guest only")
    mtu = int(Path("/test-mtu").read_text())
    for name, iface in zip(names, ifaces, strict=True):
        command("ip", "-n", name, "link", "set", iface, "mtu", str(mtu))
    workload = Path("/workload").read_text()
    multi = workload == "multi"
    udp = workload == "udp"
    dst = "fd27:1::2" if multi else "192.0.2.2"
    opt = SimpleNamespace(udp_mbps=None, udp_length=None, tcp_mbps=None,
                          return_mbps=(int(Path("/return-mbps").read_text()) or None) if udp else None,
                          streams=4 if multi else 1, ipv6=multi, seconds=3, ping_ms=10,
                          udp_buffer_bytes=int(Path("/udp-buffer").read_text()) if udp else 0,
                          udp_burst=int(Path("/udp-burst").read_text()) if udp else 1,
                          reply_bytes=int(Path("/reply-bytes").read_text()) or None)
    # Vary just one thing per comparison. For window tests, keep the same
    # timer on both sides and change only the bulk connections' buffers.
    policies = [(False, 0), (True, 0)]
    if workload == "window":
        policies = [(True, 0), (True, int(Path("/tcp-buffer").read_text()))]
    elif limits[-1] == 1:
        # Filling the block always triggers a send, regardless of the timer.
        policies = [(False, 0)]
    if Path("/reverse-order").is_file():
        policies.reverse()
    cases = list(workloads(dict(repeat=1, mixed=not udp, datagrams=udp, mtu=mtu)))
    for adaptive, window in policies:
        opt.tcp_buffer_bytes = window
        with ExitStack() as stack:
            workers = []
            if workload == "busy":
                for _ in range(2):
                    workers.append(stack.enter_context(child(sys.executable, "-B", "-c", CPU_LOAD)))
            if adaptive:
                for name, iface in zip(names, ifaces, strict=True):
                    stack.enter_context(adaptive_timer(name, iface))
            settings = dict(kernel=os.uname().release, mtu=mtu, ntb=limits[0], frames=limits[-1],
                            adaptive=adaptive)
            idle = ping_samples(names[0], dst, opt.ping_ms)
            require(idle["n"] == 100 and not idle["lost"], "idle ping loss")
            if workload in ("mixed", "bursts", "followups"):
                burst = workload == "bursts"
                download = int(Path("/download-bytes").read_text()) if workload == "followups" else None
                count = 20 if burst or download else 100
                for row in request_test(*names, dst, count, burst, download=download):
                    stats = {key: round(value, 5) for key, value in row["ms"].items()}
                    if download:
                        stats.update(download_bytes=download,
                                     download_median_ms=round(row["download_ms"]["median"], 5),
                                     download_p95_ms=round(row["download_ms"]["p95"], 5),
                                     combined_median_ms=round(row["combined_ms"]["median"], 5),
                                     combined_p95_ms=round(row["combined_ms"]["p95"], 5),
                                     elapsed_gap_ms=round(row["elapsed_gap_ms"]["median"], 5))
                    print("GUEST REQUEST", json.dumps(dict(
                        **settings, reply_bytes=row["reply_bytes"], gap_ms=row["gap_ms"], **stats)))
                if burst or download:
                    continue
            for direction, target, param in cases:
                if udp:
                    opt.udp_mbps, opt.udp_length = target, param
                else:
                    opt.tcp_mbps, opt.return_mbps = target, param
                result = trial(names, ifaces, dst, direction, opt)
                if workload == "window":
                    settings.update(comparison="window", **result["tcp_socket"])
                print("GUEST MIX", json.dumps(dict(
                    **settings, idle_ms=round(idle["median"], 4), cpu_workers=len(workers),
                    **metrics(result, opt))))
            require(all(p.poll() is None for p in workers), "CPU load ended too soon")
    for name, iface in zip(names, ifaces, strict=True):
        path = f"/sys/class/net/{iface}/cdc_ncm/tx_timer_usecs"
        timer = command(*ns(name, "sh", "-ec", f"read n <{path}; echo $n"))
        require(int(timer) == 400, "adaptive timer did not restore the driver default")
