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
    settings = [e["values"] for e in events if e["kind"] == "profile"]
    if settings:
        require(len(settings) == 2 and settings[0] == settings[1], "different host settings")
    config = settings[0] if settings else {}
    records = [e for e in events if e["kind"] == "test"]
    require(len(records) == opt["repeat"] * len(opt["directions"]), "incomplete run")
    for number, result in enumerate(records, 1):
        receivers = [v for k, v in result["summary"].items() if k.startswith("sum_received")]
        require(len(receivers) == (2 if result["direction"] == "both" else 1), "missing receiver")
        seconds = max(s["seconds"] for s in receivers)
        total = sum(s["bytes"] for s in receivers)
        rate = 8 * total / (1e9 * seconds)
        require(abs(seconds-opt["seconds"]) < .1 and
                math.isclose(rate, result["gbps"], rel_tol=.0001), "check measurement window")
        counters = list(zip(result["before"], result["after"], strict=True))
        require(len(counters) == 2, "missing interface counters")

        def delta(section, key):
            return sum(b["net"][section][key] - a["net"][section][key] for a, b in counters)

        def extra(key):
            return sum(b["driver"].get(key, 0) - a["driver"].get(key, 0) for a, b in counters)

        overhead = extra("tx_overhead")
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
                   framing_pct=round(100*overhead/(delta("tx", "bytes")+overhead), 3) if overhead else "",
                   host_busy_cores=round(result["busy_cores"], 3))


def summary(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["series"]].append(row)
    print("series                    fwd     rev    both  idle_ms  retx  tx_drops")
    for name, group in groups.items():
        rates = []
        for direction in ("fwd", "rev", "both"):
            samples = [r["gbps"] for r in group if r["direction"] == direction]
            rates.append(f"{statistics.median(samples):7.3f}" if samples else "      -")
        print(f"{name:23s}", *rates, f"{group[0]['idle_ms']:8.3f}",
              f"{sum(r['retransmits'] for r in group):5}",
              f"{sum(r['tx_drops'] for r in group):9}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--csv", action="store_true")
    args = parser.parse_args()
    rows = [r for f in args.files for r in trials(f)]
    if args.csv:
        writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    else:
        summary(rows)
