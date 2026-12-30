"""Validate benchmark JSON lines and print comparable per-run rows."""
import argparse
import csv
from collections import defaultdict
import json
import math
from pathlib import Path
import statistics
import sys

from fixture import require


def trials(path):
    events = [json.loads(line) for line in path.read_text().splitlines()]
    fixture, = [e for e in events if e["kind"] == "fixture"]
    idle, = [e["rtt"] for e in events if e["kind"] == "idle"]
    opt = fixture["args"]
    udp = bool(opt.get("udp_mbps"))
    settings = [e["values"] for e in events if e["kind"] == "profile"]
    if settings:
        require(len(settings) == 2 and settings[0] == settings[1], "different host settings")
    config = settings[0] if settings else {}
    records = [e for e in events if e["kind"] == "test"]
    schedule = opt["directions"]
    expected = [schedule[(i+j) % len(schedule)] for i in range(opt["repeat"])
                for j in range(len(schedule))]
    require(expected and [r["direction"] for r in records] == expected, "incomplete or misordered run")
    for number, result in enumerate(records, 1):
        # iperf uses different meanings for the UDP and TCP "sender"
        # field. Identify the receiving totals by direction and key.
        directions = {"rev": ["rev"], "fwd": ["fwd"], "both": ["fwd", "rev"]}[result["direction"]]
        receivers = [result["summary"][k] for k in ("sum_received", "sum_received_bidir_reverse")
                     if k in result["summary"]]
        require(len(receivers) == len(directions), "missing receiver")
        seconds = max(s["seconds"] for s in receivers)
        total = sum(s["bytes"] for s in receivers)
        rate = 8 * total / (1e9 * seconds)
        by_direction = {d: round(8e-9*s["bytes"]/seconds, 6)
                        for d, s in zip(directions, receivers, strict=True)}
        if udp:
            packets = sum(s["packets"] for s in receivers)
            lost = sum(s["lost_packets"] for s in receivers)
            require(packets > 0 and 0 <= lost <= packets, "invalid UDP loss counters")
        require(all(abs(s["seconds"]-opt["seconds"]) < .1 for s in receivers) and
                math.isclose(rate, result["gbps"], rel_tol=.0001), "check measurement window")
        counters = list(zip(result["before"], result["after"], strict=True))
        require(len(counters) == 2, "missing interface counters")

        def delta(section, key):
            return sum(b["net"][section][key] - a["net"][section][key] for a, b in counters)

        def extra(key):
            return sum(b["driver"].get(key, 0) - a["driver"].get(key, 0) for a, b in counters)

        overhead = extra("tx_overhead")
        blocks = extra("tx_ntbs")
        # Interface/driver counters span the omitted warm-up too. Use the
        # complete iperf interval duration for an approximate transport rate.
        period = sum(i["sum"]["seconds"] for i in result["intervals"])
        require(abs(period - opt["seconds"] - 1) < .15, "missing warm-up or interval")
        traffic = delta("tx", "bytes") + overhead
        require(traffic > 0 and overhead >= 0 and blocks >= 0, "counter reset")
        require(opt["driver"] != "cdc_ncm" or blocks > 0, "missing NCM counters")
        rtt = result["rtt"]
        yield dict(series=path.stem, trial=number, driver=opt["driver"], mtu=opt["mtu"],
                   streams=opt["streams"], direction=result["direction"],
                   ntb=config.get("tx_max", ""), frames=config.get("wNtbOutMaxDatagrams", ""),
                   timer_us=config.get("tx_timer_usecs", ""), min_tx_pkt=config.get("min_tx_pkt", ""),
                   seconds=round(seconds, 6), received_bytes=total, gbps=round(rate, 6),
                   retransmits=result["retrans"], tx_drops=delta("tx", "dropped"),
                   rx_drops=delta("rx", "dropped"), errors=delta("tx", "errors")+delta("rx", "errors"),
                   idle_ms=round(idle["mean"], 4), loaded_ms=round(rtt["mean"], 4),
                   p95_ms=rtt["p95"], lost_pings=rtt["lost"],
                   framing_pct=round(100*overhead/traffic, 3) if blocks else "",
                   tx_ntbs=blocks or "", bytes_per_ntb=round(traffic/blocks, 1) if blocks else "",
                   frames_per_ntb=round(delta("tx", "packets")/blocks, 3) if blocks else "",
                   ncm_tx_gbps_incl_warmup=round(8e-9*traffic/period, 4) if blocks else "",
                   ntb_full_pct=round(100*extra("tx_reason_ntb_full")/blocks, 3) if blocks else "",
                   ntb_frame_limit_pct=round(100*extra("tx_reason_max_datagram")/blocks, 3) if blocks else "",
                   ntb_timer_pct=round(100*extra("tx_reason_timeout")/blocks, 3) if blocks else "",
                   host_busy_cores=round(result["busy_cores"], 3),
                   fwd_gbps=by_direction.get("fwd", ""), rev_gbps=by_direction.get("rev", ""),
                   idle_lost_pings=idle["lost"], protocol="udp" if udp else "tcp",
                   udp_offered_mbps_per_direction=opt.get("udp_mbps"), udp_length=opt.get("udp_length"),
                   udp_packets=packets if udp else None, udp_lost=lost if udp else None,
                   udp_loss_pct=round(100*lost/packets, 5) if udp else None)


def summary(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["series"]].append(row)
    print("series                    fwd     rev    both  idle_ms  retx  tx_drops  UDP lost")
    for name, group in groups.items():
        rates = []
        for direction in ("fwd", "rev", "both"):
            samples = [r["gbps"] for r in group if r["direction"] == direction]
            rates.append(f"{statistics.median(samples):7.3f}" if samples else "      -")
        def count(key):
            return "-" if group[0][key] is None else str(sum(r[key] for r in group))

        print(f"{name:23s}", *rates, f"{group[0]['idle_ms']:8.3f}",
              f"{count('retransmits'):>5}", f"{count('tx_drops'):>9}", f"{count('udp_lost'):>9}")


def queue_trials(path):
    log = path.read_text().splitlines()
    require("GUEST TEST PASSED" in log, "incomplete VM run")
    rows = [json.loads(l[6:]) for l in log if l.startswith("QUEUE ")]
    require([(r["timer"], r["iteration"]) for r in rows] ==
            [(t, i) for t in (400, 40, 5) for i in range(12)], "missing queue test")
    require(len({(r["kernel"], r["frames"]) for r in rows}) == 1, "mixed log")
    for r in rows:
        expected = 128 if r["frames"] in (7, 40) else 512
        require(r["offered"] == r["received"] + r["missing"] == expected and
                r["held"] > 0 and r["drops"] == r["missing"], "unexplained frame count")
    return rows


def queue_summary(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[(r["kernel"], r["frames"], r["timer"])].append(r)
    print("kernel                    frames  timer_us  offered  missing   drops")
    for (kernel, limit, timer), group in sorted(groups.items()):
        print(f"{kernel:25s} {limit:6} {timer:9}",
              *(f"{sum(r[k] for r in group):7}" for k in ("offered", "missing", "drops")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--csv", action="store_true")
    parser.add_argument("--queues", action="store_true", help="read vm-test-queues logs")
    args = parser.parse_args()
    reader = queue_trials if args.queues else trials
    rows = [r for f in args.files for r in reader(f)]
    if args.csv:
        writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    elif args.queues:
        queue_summary(rows)
    else:
        summary(rows)
