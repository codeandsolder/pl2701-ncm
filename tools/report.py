"""Validate benchmark JSON lines and print comparable per-run rows."""
import argparse
import csv
from collections import defaultdict
from functools import partial
import json
import math
from pathlib import Path
import statistics
import sys

from bench import (NCM_COUNTERS, QUEUE_CASES, REPLIES, REQUEST_MS, comparisons, link_counters, receivers, sample_count,
                   stream_rates, workload_fields, workload_round, workloads)
from check import BURSTS, DOWNLOADS, FOLLOWUP_MS, GAP_MS, request_cases
from fixture import require
from tune import fitting_frames


def check_timings(row, count, label):
    require(row["n"] > 0 and row["lost"] >= 0 and row["n"] + row["lost"] == count and
            0 <= row["median"] <= row["p95"] <= row["p99"] <= row["max"] < math.inf and
            0 <= row["mean"] <= row["max"], f"inconsistent {label} samples")


def check_pings(row, count):
    check_timings(row, count, "ping")


def probe_results(row, size, seconds):
    probes = {k: v for k, v in row.items() if k.startswith("probe_")}
    if not size:
        require(not probes, "unexpected TCP probes")
        return {}
    rtt = {"probe_bytes", "probe_samples", "probe_late", "probe_median_ms", "probe_p95_ms", "probe_p99_ms"}
    scheduled = {"probe_deadline_misses", "probe_scheduled_p95_ms", "probe_scheduled_p99_ms"}
    require(set(probes) in (rtt, rtt | scheduled) and
            size in REPLIES and probes["probe_bytes"] == size and
            probes["probe_samples"] == sample_count(REQUEST_MS, seconds) and
            0 <= probes["probe_late"] <= probes["probe_samples"] and
            0 < probes["probe_median_ms"] <= probes["probe_p95_ms"] <= probes["probe_p99_ms"] < math.inf,
            "inconsistent TCP probes")
    if "probe_deadline_misses" in probes:
        missed, count = probes["probe_deadline_misses"], probes["probe_samples"]
        require(isinstance(missed, int) and probes["probe_late"] <= missed <= count and
                probes["probe_p95_ms"] <= probes["probe_scheduled_p95_ms"] <= probes["probe_scheduled_p99_ms"]
                and probes["probe_p99_ms"] <= probes["probe_scheduled_p99_ms"] < math.inf,
                "inconsistent scheduled replies")
        for percentile in (95, 99):
            rank = math.ceil(percentile/100 * count)
            wait = probes[f"probe_scheduled_p{percentile}_ms"]
            require((wait >= REQUEST_MS) == (rank > count-missed), "inconsistent missed deadlines")
    return probes


def check_buffers(row, protocol, requested):
    # Historical captures predate socket size logging. Once any of the
    # three sizes is present, require the complete set even for defaults.
    field = f"{protocol}_buffer_bytes"
    actual = [f"{protocol}_client_{name}" for name in ("sndbuf", "rcvbuf")]
    if not requested and not any(k in row for k in (field, *actual)):
        return
    require(row.get(field) == requested and requested >= 0 and
            all(row.get(k, 0) >= max(1, requested) for k in actual),
            f"unexpected {protocol.upper()} buffer size")


def return_traffic(result, opt):
    """Keep the other receiver's slightly longer window out of foreground goodput."""
    offered = opt.get("return_mbps")
    other = result.get("background")
    require(bool(offered) == bool(other), "missing or unexpected return traffic")
    if not other:
        return {}
    settings = other["start"]["test_start"]
    require(result["direction"] in ("fwd", "rev") and
            settings["protocol"] == "TCP" and settings["num_streams"] == 1 and
            not settings["bidir"] and settings["reverse"] == (result["direction"] == "fwd") and
            settings["target_bitrate"] == offered * 1_000_000, "incorrect return traffic")
    rx = other["end"]["sum_received"]
    require(abs(rx["seconds"] - opt["seconds"] - 1) < .1 and rx["bytes"] > 0,
            "check return traffic window")
    return dict(return_mbps=offered, return_rx_mbps=round(8e-6*rx["bytes"]/rx["seconds"], 3),
                return_retransmits=other["end"]["sum_sent"]["retransmits"])


def phases(path, *, checks=False):
    events = [json.loads(line) for line in path.read_text().splitlines()]
    fixtures = [e for e in events if e["kind"] == "fixture"]
    require(len(fixtures) == 1, f"{path}: incomplete or concatenated benchmark")
    fixture, = fixtures
    opt = fixture["args"]
    settings = [e["values"] for e in events if e["kind"] == "profile"]
    if settings:
        require(len(settings) == 2 and settings[0] == settings[1], "different host settings")
    config = settings[0] if settings else {}
    starts = [i for i, e in enumerate(events) if e["kind"] == "phase"]
    if checks:
        require(opt.get("compare_adaptive") and events[-1]["kind"] == "verified",
                "expected a complete check.py timer comparison including payload verification")
        events.pop()
    if not opt.get("compare_adaptive"):
        require(not starts, "unexpected comparison")
        yield fixture, config, events, None, opt.get("adaptive")
        return
    order = [(events[i]["pair"], events[i]["adaptive"]) for i in starts]
    require(opt["driver"] == "cdc_ncm" and not opt.get("adaptive") and config and order and
            order == list(comparisons(opt["repeat"])), "incomplete or misordered timer comparison")
    allowed = ("phase", "request", "adaptive") if checks else ("phase", "idle", "test", "adaptive")
    require(all(e["kind"] in ("fixture", "profile") for e in events[:starts[0]]) and
            all(e["kind"] in allowed for e in events[starts[0]:]),
            "unexpected comparison events")
    for (pair, adaptive), start, end in zip(order, starts, starts[1:]+[len(events)], strict=True):
        yield fixture, config, events[start+1:end], pair, adaptive


def timer_records(fixture, config, events, adaptive):
    workers = [e for e in events if e["kind"] == "adaptive"]
    if adaptive:
        # Two separate namespaces can both contain an interface named usb0.
        # Historical cable logs predate the namespace field.
        if "namespaces" in fixture:
            names = fixture["namespaces"]
            require(len(names) == len(set(names)) == len(fixture["ifaces"]) == 2 and
                    {(e.get("namespace"), e["iface"]) for e in workers} ==
                    set(zip(names, fixture["ifaces"], strict=True)),
                    "incomplete adaptive timer run in the two test namespaces")
        require(len(workers) == 2 and sorted(e["iface"] for e in workers) == sorted(fixture["ifaces"]) and
                all(e["original_us"] == e["restored_us"] == int(config["tx_timer_usecs"]) for e in workers),
                "incomplete adaptive timer run")
    else:
        require(not workers, "unexpected timer change during fixed run")
    return len(workers)


def trials(path):
    for phase in phases(path):
        yield from phase_trials(path, *phase)


def phase_trials(path, fixture, config, events, pair, adaptive):
    opt = fixture["args"]
    idle_rows = [e["rtt"] for e in events if e["kind"] == "idle"]
    require(len(idle_rows) == 1, f"{path}: incomplete or concatenated benchmark")
    idle, = idle_rows
    if opt.get("ping_ms"):
        check_pings(idle, sample_count(opt["ping_ms"]))
    rate, param = workload_fields(opt)
    udp = rate == "udp_mbps"
    workers = timer_records(fixture, config, events, adaptive)
    records = [e for e in events if e["kind"] == "test"]
    observed = [(r["direction"], r.get(rate, opt.get(rate)), r.get(param, opt.get(param))) for r in records]
    expected = workloads(opt) if pair is None else workload_round(opt, pair-1)
    require(observed and observed == list(expected), "incomplete or misordered run")
    if pair is not None:
        require([e["kind"] for e in events] == ["idle"] + ["test"]*len(records) + ["adaptive"]*workers,
                "misordered comparison events")
    for number, result in enumerate(records, 1):
        _, target, value = observed[number-1]
        background = return_traffic(result, opt | {param: value, rate: target})
        rx, seconds = receivers(result["summary"], result["direction"], opt["seconds"])
        total = sum(s["bytes"] for s in rx.values())
        gbps = 8 * total / (1e9 * seconds)
        by_direction = {d: round(8e-9*s["bytes"]/seconds, 6) for d, s in rx.items()}
        protocol = "udp" if udp else "tcp"
        buffers = result.get(protocol + "_socket", {})
        check_buffers(buffers, protocol, opt.get(protocol + "_buffer_bytes", 0))
        udp_stats = result.get("udp_counters", {}).copy()
        require(not udp_stats or (udp and min(udp_stats.values()) >= 0), "invalid UDP host counters")
        if udp:
            burst = opt.get("udp_burst", 1)
            require(1 <= burst <= 1000, "invalid UDP burst size")
            udp_stats["udp_burst"] = burst
            for direction, receiver in rx.items():
                require(receiver["packets"] > 0 and 0 <= receiver["lost_packets"] <= receiver["packets"]
                        and 0 <= receiver.get("jitter_ms", 0) < math.inf, "invalid UDP receiver counters")
                for key in ("packets", "lost_packets", "jitter_ms"):
                    udp_stats[f"udp_{direction}_{key}"] = receiver.get(key)
            packets = sum(s["packets"] for s in rx.values())
            lost = sum(s["lost_packets"] for s in rx.values())
        require(math.isclose(gbps, result["gbps"], rel_tol=.0001), "check measurement window")
        counts = link_counters(result["before"], result["after"], ncm=opt["driver"] == "cdc_ncm")
        schedulers = {c.get("qdisc") for c in result["before"] + result["after"]}
        require(len(schedulers) == 1 and (not opt.get("qdisc") or opt["qdisc"] in schedulers),
                "inconsistent queue disciplines")

        overhead = counts.get("tx_overhead", 0)
        blocks = counts.get("tx_ntbs", 0)
        # Interface/driver counters span the omitted warm-up too. Use the
        # complete iperf interval duration for an approximate transport rate.
        period = sum(i["sum"]["seconds"] for i in result["intervals"])
        require(abs(period - opt["seconds"] - 1) < .15, "missing warm-up or interval")
        if background:
            period = sum(i["sum"]["seconds"] for i in result["background"]["intervals"])
            require(abs(period - opt["seconds"] - 2) < .15, "missing return interval")
        traffic = counts["tx_bytes"] + overhead
        require(traffic > 0, "no network traffic")
        require(opt["driver"] != "cdc_ncm" or blocks > 0, "missing NCM counters")
        rtt = result["rtt"]
        if opt.get("ping_ms"):
            check_pings(rtt, sample_count(opt["ping_ms"], opt["seconds"]))
        yield dict(series=path.stem, trial=number, driver=opt["driver"], mtu=opt["mtu"],
                   streams=opt["streams"], direction=result["direction"],
                   ntb=config.get("tx_max", ""), frames=config.get("wNtbOutMaxDatagrams", ""),
                   timer_us="adaptive" if adaptive else config.get("tx_timer_usecs", ""),
                   **({"pair": pair} if pair is not None else {}),
                   min_tx_pkt=config.get("min_tx_pkt", ""),
                   seconds=round(seconds, 6), received_bytes=total, gbps=round(gbps, 6),
                   retransmits=result["retrans"], tx_drops=counts["tx_drops"],
                   rx_drops=counts["rx_drops"], errors=counts["errors"],
                   idle_ms=round(idle["mean"], 4), loaded_ms=round(rtt["mean"], 4),
                   p95_ms=rtt["p95"], lost_pings=rtt["lost"],
                   framing_pct=round(100*overhead/traffic, 3) if blocks else "",
                   tx_ntbs=blocks or "", bytes_per_ntb=round(traffic/blocks, 1) if blocks else "",
                   frames_per_ntb=round(counts["tx_frames"]/blocks, 3) if blocks else "",
                   ncm_tx_gbps_incl_warmup=round(8e-9*traffic/period, 4) if blocks else "",
                   ntb_full_pct=round(100*counts["tx_byte_limit"]/blocks, 3) if blocks else "",
                   ntb_frame_limit_pct=round(100*counts["tx_frame_limit"]/blocks, 3) if blocks else "",
                   ntb_timer_pct=round(100*counts["tx_timeouts"]/blocks, 3) if blocks else "",
                   host_busy_cores=round(result["busy_cores"], 3),
                   fwd_gbps=by_direction.get("fwd", ""), rev_gbps=by_direction.get("rev", ""),
                   idle_lost_pings=idle["lost"], protocol=protocol,
                   udp_offered_mbps_per_direction=target if udp else None, udp_length=value if udp else None,
                   udp_packets=packets if udp else None, udp_lost=lost if udp else None,
                   udp_loss_pct=round(100*lost/packets, 5) if udp else None,
                   ip_version=6 if opt.get("ipv6") else 4, tcp_mbps=None if udp else target,
                   **buffers, **udp_stats,
                   **({} if udp else stream_rates(result["summary"], rx, seconds, opt["streams"])),
                   qdisc=schedulers.pop(), qdisc_drops=counts["qdisc_drops"],
                   **{k: v for k, v in counts.items() if k.startswith(("fwd_", "rev_"))},
                   bql_bytes=opt.get("bql_bytes"), ping_ms=opt.get("ping_ms"),
                   idle_samples=idle.get("n"), idle_p95_ms=idle.get("p95"),
                   loaded_samples=rtt.get("n"), median_ms=rtt.get("median"), p99_ms=rtt.get("p99"),
                   max_ms=rtt.get("max"), return_mbps=background.get("return_mbps"),
                   return_rx_mbps=background.get("return_rx_mbps"),
                   return_retransmits=background.get("return_retransmits"),
                   **probe_results(result, opt.get("reply_bytes"), opt["seconds"]))


def duplex_split(group, unit, places):
    """Keep simultaneous receiver rates distinct from the separate one-way runs."""
    duplex = [r for r in group if r["direction"] == "both"]
    keys = ("fwd_" + unit, "rev_" + unit)
    if not duplex or any(k not in r for r in duplex for k in keys):
        return "-"
    return "/".join(f"{statistics.median(r[k] for r in duplex):.{places}f}" for k in keys)


def group_median(rows, key):
    return statistics.median(r[key] for r in rows)


def group_total(rows, key):
    return "-" if any(r.get(key) is None for r in rows) else sum(r[key] for r in rows)


def direction_medians(rows, key):
    for direction in ("fwd", "rev", "both"):
        samples = [r[key] for r in rows if r["direction"] == direction]
        yield f"{statistics.median(samples):7.3f}" if samples else "      -"


def summary(rows):
    require(rows, "no completed trials")
    groups = defaultdict(list)
    paired = defaultdict(lambda: defaultdict(dict))
    udp = any(r["protocol"] == "udp" for r in rows)
    scheduled = any("probe_deadline_misses" in r for r in rows)
    for row in rows:
        name = row["series"]
        if row["ip_version"] == 6:
            name += " IPv6"
        if row["streams"] > 1:
            name += f" {row['streams']}x"
        if row.get("probe_bytes"):
            name += f" +{row['probe_bytes']}B"
        if row["protocol"] == "udp":
            name += f" UDP {row['udp_offered_mbps_per_direction']} {row['udp_length']}B"
            if row["udp_burst"] > 1:
                name += f" burst={row['udp_burst']}"
            if row["return_mbps"]:
                name += f" +TCP {row['return_mbps']}"
        elif row["tcp_mbps"] or row["return_mbps"]:
            name += f" {row['tcp_mbps'] or 'max'}/{row['return_mbps'] or '-'}"
        window = row.get(row["protocol"] + "_buffer_bytes")
        if window:
            name += f" buf={window}"
        if row.get("pair"):
            adaptive = row["timer_us"] == "adaptive"
            samples = paired[name, row["direction"]][row["pair"], row["trial"]]
            require(adaptive not in samples, "duplicate paired result, use distinct file names")
            samples[adaptive] = row
            name += " adaptive" if adaptive else f" {row['timer_us']}us"
        groups[name].append(row)
    width = max(23, *map(len, groups))
    print(f"{'series / target Mbps':{width}} fwd_Gbps rev_Gbps both_Gbps duplex_fwd/rev  return_Mbps  idle_ms",
          " p95_fwd/rev/both_ms  ping_lost  retx  tx_drops q_drops",
          *([" UDP_lost RX_buf"] if udp else []),
          "reply_p95_fwd/rev/both_ms" if any(r.get("probe_bytes") for r in rows) else "",
          *([f"miss_{REQUEST_MS}ms"] if scheduled else []))
    for name, group in groups.items():
        medians = partial(direction_medians, group)
        count = partial(group_total, group)
        returns = [r["return_rx_mbps"] for r in group if r["return_mbps"]]
        rate = f"{statistics.median(returns):.1f}" if returns else "-"
        retries = "-"
        if group[0]["protocol"] == "tcp" or returns:
            retries = sum((r["retransmits"] or 0) + (r["return_retransmits"] or 0) for r in group)
        fwd, rev, both = medians("gbps")
        idle = statistics.median(r["idle_ms"] for r in group)
        print(f"{name:{width}} {fwd:>8} {rev:>8} {both:>9} {duplex_split(group, 'gbps', 3):>14}",
              f"{rate:>12} {idle:8.3f}",
              *medians("p95_ms"), f"{count('lost_pings'):>9}", f"{retries:>5}",
              f"{count('tx_drops'):>9}", f"{count('qdisc_drops'):>7}",
              *([f"{count('udp_lost'):>9} {count('udp_rcvbuf_errors'):>6}"] if udp else []),
              *(medians("probe_p95_ms") if group[0].get("probe_bytes") else ()),
              *([f"{count('probe_deadline_misses'):>9}"] if scheduled else []))
    if paired:
        paired_summary(paired, width, scheduled)


def paired_change(samples, key, percent=False):
    values = []
    for sample in samples.values():
        fixed, adaptive = sample[False].get(key), sample[True].get(key)
        if fixed is None or adaptive is None or (percent and not fixed):
            return "-"
        values.append(100*(adaptive/fixed-1) if percent else adaptive-fixed)
    return format(statistics.median(values), "+.1f" if percent else "+.3f")


def paired_summary(groups, width, scheduled):
    """Compare like workloads within each repeat before taking medians."""
    print("\nAdaptive minus fixed, median change within pairs")
    print(f"{'series / target Mbps':{width}} dir  pairs  rate_% duplex_fwd/rev_%  back_%  p95_ms  p99_ms",
          "reply_p95_ms reply_p99_ms UDP_jitter_fwd/rev_ms",
          *(["scheduled_p95_ms"] if scheduled else []))
    for (name, direction), samples in groups.items():
        require(all(len(s) == 2 for s in samples.values()), "unpaired timer result")

        change = partial(paired_change, samples)
        jitter = "/".join(change(f"udp_{d}_jitter_ms") for d in ("fwd", "rev"))
        split = "/".join(change(d+"_gbps", True) for d in ("fwd", "rev")) if direction == "both" else "-"
        print(f"{name:{width}} {direction:4s} {len(samples):5d} {change('gbps', True):>7}",
              f"{split:>16} {change('return_rx_mbps', True):>7} {change('p95_ms'):>7} {change('p99_ms'):>7}",
              f"{change('probe_p95_ms'):>13} {change('probe_p99_ms'):>12} {jitter:>21}",
              *([f"{change('probe_scheduled_p95_ms'):>16}"] if scheduled else []))


def guest_rows(path, prefix):
    log = path.read_text().splitlines()
    require("GUEST TEST PASSED" in log, "incomplete VM run")
    return [json.loads(line[len(prefix):]) for line in log if line.startswith(prefix)]


def policies(first):
    if first["frames"] == 1:
        return (False,)
    return first["adaptive"], not first["adaptive"]


def tuning_trials(path):
    rows = guest_rows(path, "GUEST MIX ")
    require(len({(r["kernel"], r["ntb"], r["frames"], r["mtu"], r.get("ip_version", 4), r.get("comparison"),
                  r.get("streams", 1), r.get("cpu_workers", 0), r.get("probe_bytes"),
                  r.get("udp_buffer_bytes", 0), r.get("udp_burst", 1))
                 for r in rows}) == 1, "incomplete or mixed tuning runs")
    first = rows[0]
    udp = bool(first.get("udp_length"))
    if udp:
        require(len({r["return_target"] for r in rows}) == 1, "mixed TCP return rates")
    expected = list(workloads(dict(repeat=1, mixed=not udp, datagrams=udp, mtu=first["mtu"],
                                  ipv6=first.get("ip_version") == 6)))
    window = first.get("comparison") == "window"
    order = (True, True) if window else policies(first)
    require([r["adaptive"] for r in rows] == [mode for mode in order for _ in expected], "wrong tuning order")
    if window:
        # Both halves use adaptive timers. One uses the kernel defaults
        # and the other requests a fixed buffer for all iperf3 sockets.
        sizes = [r["tcp_buffer_bytes"] for r in rows]
        n = len(expected)
        require(not udp and first.get("probe_bytes") in REPLIES and
                sizes == [sizes[0]]*n + [sizes[n]]*n and min(sizes) == 0 < max(sizes),
                "unmatched TCP buffer comparison")
    cases = [(r["direction"], r["target"], r.get("udp_length") if udp else r["return_target"]) for r in rows]
    require(cases == expected*len(order), "unmatched traffic conditions")
    for r in rows:
        # Older measurements predate the optional guest CPU workload.
        r.setdefault("cpu_workers", 0)
        require(r["cpu_workers"] in (0, 2), "unexpected CPU load")
        probe_results(r, r.get("probe_bytes"), 3)
        if any(k.startswith(("fwd_tx_", "rev_tx_")) for k in r):
            for field in ("tx_frames", "tx_bytes", "tx_drops", *NCM_COUNTERS):
                fwd, rev = r.get("fwd_"+field, -1), r.get("rev_"+field, -1)
                require(min(fwd, rev) >= 0 and fwd + rev == r.get(field),
                        f"inconsistent per-direction {field}")
        if "tx_ntbs" in r:
            require(r["tx_ntbs"] > 0 and r["tx_frames"] > 0 and
                    min(r["tx_byte_limit"], r["tx_timeouts"]) >= 0, "invalid NCM counters")
        if "tx_bytes" in r or "tx_overhead" in r:
            require(r.get("tx_bytes", 0) > 0 and r.get("tx_overhead", -1) >= 0,
                    "invalid NCM byte counters")
            r["framing_pct"] = round(100*r["tx_overhead"]/(r["tx_bytes"] + r["tx_overhead"]), 3)
        if "fwd_mbps" in r or "rev_mbps" in r:
            fwd, rev = r["fwd_mbps"], r["rev_mbps"]
            require((fwd is not None) == (r["direction"] != "rev") and
                    (rev is not None) == (r["direction"] != "fwd") and
                    all(v > 0 for v in (fwd, rev) if v is not None) and
                    math.isclose((fwd or 0)+(rev or 0), r["mbps"], abs_tol=.0011),
                    "incorrect directional totals")
        if udp:
            check_buffers(r, "udp", r.get("udp_buffer_bytes", 0))
            if r["return_target"] is None:
                require(r["retransmits"] is None, "unexpected UDP retransmission count")
            else:
                require(r["return_target"] > 0 and r["retransmits"] is not None and r["retransmits"] >= 0,
                        "invalid TCP return flow")
            require(1 <= r.get("udp_burst", 1) <= 1000 and
                    r["udp_packets"] > 0 and 0 <= r["udp_lost"] <= r["udp_packets"] and
                    all(r.get(k, 0) >= 0 for k in ("udp_rcvbuf_errors", "udp_sndbuf_errors", "udp_in_errors",
                                                   "udp_checksum_errors", "ip_fragments")) and
                    0 <= r.get("udp_jitter_ms", 0) < math.inf, "invalid UDP run")
        else:
            check_buffers(r, "tcp", r["tcp_buffer_bytes"] if window else 0)
            require(r["retransmits"] >= 0 and not r.get("udp_length"), "invalid TCP run")
            if r.get("streams", 1) > 1:
                for d in ("fwd", "rev"):
                    if r.get(f"{d}_mbps") is None:
                        continue
                    avg = r[f"{d}_mbps"] / r["streams"]
                    low, high = r[f"{d}_slowest_mbps"], r[f"{d}_fastest_mbps"]
                    require(0 <= low <= high and low - .001 <= avg <= high + .001,
                            "inconsistent per-stream goodput")
        if r["return_target"]:
            require((r["return_mbps"] or 0) > 0, "missing return traffic")
        else:
            require(r["return_mbps"] is None, "unexpected return traffic")
        require(r["mbps"] > 0 and
                r["samples"] > 0 and r["lost"] >= 0 and r["samples"] + r["lost"] == 240 and
                (r.get("qdisc_drops") is None or r["qdisc_drops"] >= 0) and
                min(r["tx_drops"], r.get("rx_drops", 0), r.get("errors", 0)) >= 0 and
                0 <= r["median_ms"] <= r["p95_ms"] <= r["p99_ms"],
                "inconsistent guest measurements")
        yield dict(series=path.stem, **r)


def tuning_summary(rows):
    groups = defaultdict(lambda: ([], []))
    for r in rows:
        traffic = f"udp/{r['udp_length']}B" if r.get("udp_length") else f"tcp/{r.get('streams', 1)}x"
        traffic += f"/v{r.get('ip_version', 4)}"
        if r.get("cpu_workers"):
            traffic += "+CPU"
        if r.get("probe_bytes"):
            traffic += f"+{r['probe_bytes']}B"
        if r.get("udp_buffer_bytes"):
            traffic += f"+buf{r['udp_buffer_bytes']}"
        if r.get("udp_burst", 1) > 1:
            traffic += f"+burst{r['udp_burst']}"
        if r.get("comparison") == "window":
            traffic += f"+buf{r['tcp_buffer_bytes']}"
        key = (r["kernel"], r["frames"], r["ntb"], r["mtu"], traffic, r["direction"], r["target"], r["return_target"])
        groups[key][r["adaptive"]].append(r)
    udp = any(r.get("udp_length") for r in rows)
    probes = any(r.get("probe_bytes") for r in rows)
    scheduled = any("probe_deadline_misses" in r for r in rows)
    print("USB/IP guest              policy   frames   NTB   MTU traffic        dir target return runs    Mbps",
          "duplex_fwd/rev back_Mbps idle_ms  p50_ms  p95_ms  p99_ms cores frm/NTB overhead%",
          "ping_lost retx TX_drops q_drops",
          *(["UDP_lost RX_buf jitter_ms"] if udp else []), *(["reply_p95_ms late"] if probes else []),
          *([f"scheduled_p95_ms miss_{REQUEST_MS}ms"] if scheduled else []))
    for (kernel, frames, ntb, mtu, traffic, direction, target, back), pair in groups.items():
        for mode, group in zip(("default", "adaptive"), pair, strict=True):
            if not group:
                continue

            median = partial(group_median, group)
            count = partial(group_total, group)
            reverse = f"{median('return_mbps'):.1f}" if back else "-"
            cores = f"{median('busy_cores'):.2f}" if all("busy_cores" in r for r in group) else "-"
            batch = "-"
            if all("tx_ntbs" in r for r in group):
                batch = f"{count('tx_frames') / count('tx_ntbs'):.2f}"
            framing = f"{median('framing_pct'):.3f}" if all("framing_pct" in r for r in group) else "-"
            extra = []
            if udp:
                jitter = f"{median('udp_jitter_ms'):.4f}" if all("udp_jitter_ms" in r for r in group) else "-"
                extra.append(f"{count('udp_lost'):>8} {count('udp_rcvbuf_errors'):>6} {jitter:>9}")
            if probes:
                reply = f"{median('probe_p95_ms'):.3f}" if group[0].get("probe_bytes") else "-"
                extra.append(f"{reply:>12} {count('probe_late'):>4}")
            if scheduled:
                wait = (f"{median('probe_scheduled_p95_ms'):.3f}"
                        if all("probe_scheduled_p95_ms" in r for r in group) else "-")
                extra.append(f"{wait:>16} {count('probe_deadline_misses'):>9}")
            print(f"{kernel:25s} {mode:8s} {frames:6d} {ntb:5d} {mtu:5d} {traffic:12s} {direction:5s}",
                  f"{target or 'max':>6} {back or '-':>6}",
                  f"{len(group):4d} {median('mbps'):7.1f} {duplex_split(group, 'mbps', 1):>14} {reverse:>9}",
                  *(f"{median(k):7.3f}" for k in ("idle_ms", "median_ms", "p95_ms", "p99_ms")),
                  f"{cores:>5} {batch:>7} {framing:>9}",
                  f"{count('lost'):9} {count('retransmits'):>4} {count('tx_drops'):8}",
                  f"{count('qdisc_drops'):>7}", *extra)


def check_trials(path):
    """Keep the request and its preceding download together in each timer pair."""
    pairs = defaultdict(dict)
    for fixture, config, events, pair, adaptive in phases(path, checks=True):
        opt = fixture["args"]
        workers = timer_records(fixture, config, events, adaptive)
        expected = []
        for src, ip, count, burst, download in request_cases(opt, pair-1):
            if download:
                require(download in DOWNLOADS, "unexpected download size")
                cases = [(gap, 4096) for gap in FOLLOWUP_MS]
            else:
                cases = [(GAP_MS if burst else 0, size) for size in (BURSTS if burst else REPLIES)]
            expected.extend((src, ip, count, download, gap, size) for gap, size in cases)
        require(expected and [e["kind"] for e in events] == ["request"]*len(expected) + ["adaptive"]*workers,
                "incomplete request comparison")
        for row, (src, ip, count, download, gap, size) in zip(events[:len(expected)], expected, strict=True):
            require((row["host"], row.get("download_bytes"), row["gap_ms"], row["reply_bytes"]) ==
                    (ip, download, gap, size), "misordered request comparison")
            stats = row["ms"]
            check_timings(stats, count, "request")
            require(stats["n"] == count and stats["median"] > 0, "missing request replies")
            times = dict(median_ms=stats["median"], p95_ms=stats["p95"], p99_ms=stats["p99"])
            if download:
                bulk, pause = row["download_ms"], row["elapsed_gap_ms"]
                check_timings(bulk, count, "download")
                check_timings(pause, count, "gap")
                require(bulk["n"] == pause["n"] == count and bulk["median"] > 0 and pause["median"] >= gap,
                        "inconsistent download timing")
                times.update(file_median_ms=bulk["median"], file_p95_ms=bulk["p95"], gap_median_ms=pause["median"])
                if "combined_ms" in row:
                    combined = row["combined_ms"]
                    check_timings(combined, count, "combined")
                    require(combined["n"] == count and math.isclose(combined["mean"], bulk["mean"]+stats["mean"])
                            and all(combined[k] >= max(bulk[k], stats[k]) for k in ("median", "p95", "p99", "max")),
                            "inconsistent combined time")
                    times.update(combined_median_ms=combined["median"], combined_p95_ms=combined["p95"])
            pairs[pair, src, count, download, gap, size][adaptive] = times
    for (pair, src, count, download, gap, size), sample in pairs.items():
        fixed, auto = sample[False], sample[True]
        require(fixed.keys() == auto.keys(), "incomplete paired request timings")
        yield dict(series=path.stem, kernel=fixture["kernel"], mtu=opt["mtu"], ntb=config["tx_max"],
                   frames=config["wNtbOutMaxDatagrams"], fixed_us=config["tx_timer_usecs"], pair=pair,
                   request_direction="rev" if src else "fwd", ip_version=6 if src else 4, n=count,
                   download_bytes=download, gap_ms=gap, reply_bytes=size,
                   **{"fixed_"+k: v for k, v in fixed.items()}, **{"adaptive_"+k: v for k, v in auto.items()},
                   p95_change_pct=100*(auto["p95_ms"]/fixed["p95_ms"]-1))


def check_summary(rows):
    groups = defaultdict(list)
    seen = set()
    for row in rows:
        key = (row["series"], row["fixed_us"], row["request_direction"], row["ip_version"],
               row["download_bytes"] or 0, row["gap_ms"], row["reply_bytes"])
        require((key, row["pair"]) not in seen, "duplicate paired result, use distinct file names")
        seen.add((key, row["pair"]))
        groups[key].append(row)
    combined = any("fixed_combined_p95_ms" in row for row in rows)
    print("series fixed_us request file_KiB gap_ms reply_B pairs fixed_p95_ms adaptive_p95_ms change_%",
          "fixed_file_ms adaptive_file_ms", *(["fixed_combined_p95_ms adaptive_combined_p95_ms"] if combined else []))
    for (name, timer, direction, ipv, download, gap, size), group in sorted(groups.items()):
        middle = partial(group_median, group)
        extra = []
        if combined:
            for policy in ("fixed", "adaptive"):
                key = policy+"_combined_p95_ms"
                extra.append(f"{middle(key):21.3f}" if all(key in r for r in group) else "-")
        print(f"{name} {timer:>8} {direction}/v{ipv} {download//1024:8d} {gap:6d} {size:7d} {len(group):5d}",
              f"{middle('fixed_p95_ms'):12.3f} {middle('adaptive_p95_ms'):15.3f} {middle('p95_change_pct'):+8.1f}",
              *(f"{middle(k+'_file_median_ms'):13.3f}" if download else "-" for k in ("fixed", "adaptive")), *extra)


def request_trials(path):
    rows = guest_rows(path, "GUEST REQUEST ")
    require(len({(r["kernel"], r["ntb"], r["frames"], r["mtu"], r.get("download_bytes"))
                 for r in rows}) == 1, "incomplete or mixed request tests")
    download = rows[0].get("download_bytes")
    if download is not None:
        require(download in DOWNLOADS, "unexpected download size")
        require(len({("combined_median_ms" in r) for r in rows}) == 1, "mixed combined timing formats")
        cases = [(gap, 4096) for gap in FOLLOWUP_MS]
        count = 20
    else:
        gap = rows[0].get("gap_ms", 0)
        require(gap in (0, GAP_MS) and all(r.get("gap_ms", 0) == gap for r in rows), "mixed request gaps")
        sizes, count = (BURSTS, 20) if gap else (REPLIES, 100)
        cases = [(gap, size) for size in sizes]
    require([(r["adaptive"], r.get("gap_ms", 0), r["reply_bytes"]) for r in rows] ==
            [(policy, gap, size) for policy in policies(rows[0]) for gap, size in cases],
            "wrong request test order")
    for r in rows:
        require(r["n"] == count and not r["lost"] and
                0 < r["median"] <= r["p95"] <= r["p99"] <= r["max"] < math.inf,
                "inconsistent request measurements")
        if download:
            require(0 < r["download_median_ms"] <= r["download_p95_ms"] < math.inf and
                    r["gap_ms"] <= r["elapsed_gap_ms"] < math.inf, "inconsistent download timing")
            if "combined_median_ms" in r or "combined_p95_ms" in r:
                require(max(r["download_median_ms"], r["median"]) <= r.get("combined_median_ms", 0) <=
                        r.get("combined_p95_ms", 0) < math.inf and
                        r["combined_p95_ms"] >= max(r["download_p95_ms"], r["p95"]), "inconsistent combined time")
        yield dict(series=path.stem, **r)


def request_summary(rows):
    groups = defaultdict(list)
    for r in rows:
        key = (r["kernel"], r["frames"], r["ntb"], r["mtu"], r.get("download_bytes", 0), r.get("gap_ms", 0),
               r["reply_bytes"], r["adaptive"])
        groups[key].append(r)
    downloads = any("download_bytes" in r for r in rows)
    combined = any("combined_p95_ms" in r for r in rows)
    print("USB/IP guest              policy   frames   NTB   MTU gap_ms   reply_B runs   p50_ms   p95_ms   p99_ms",
          *(["after_KiB file_p50_ms file_p95_ms gap_p50_ms"] if downloads else []),
          *(["combined_p50_ms combined_p95_ms"] if combined else []))
    for (kernel, frames, ntb, mtu, download, gap, reply, adaptive), group in sorted(groups.items()):
        mode = "adaptive" if adaptive else "default"
        extra = []
        if download:
            extra = [f"{download//1024:9d}"]
            extra.extend(f"{statistics.median(r[k] for r in group):11.3f}"
                         for k in ("download_median_ms", "download_p95_ms", "elapsed_gap_ms"))
            if combined:
                for key in ("combined_median_ms", "combined_p95_ms"):
                    extra.append(f"{group_median(group, key):15.3f}" if all(key in r for r in group) else "-")
        print(f"{kernel:25s} {mode:8s} {frames:6d} {ntb:5d} {mtu:5d} {gap:6d} {reply:9d} {len(group):4d}",
              *(f"{statistics.median(r[k] for r in group):8.3f}" for k in ("median", "p95", "p99")), *extra)


def timer_cost(path, phase, worker):
    """Cost of one helper over a complete pass, including the idle periods."""
    spent = {int(k): v for k, v in worker["seconds_by_timer"].items()}
    elapsed = sum(spent.values())
    changes = worker["changes"]
    require(worker["original_us"] == worker["restored_us"], "timer was not restored")
    require(0 < elapsed < math.inf and min(spent.values()) >= 0 and changes >= 0, "invalid timer durations")
    samples = worker.get("samples")
    cpu = worker.get("cpu_seconds")
    if samples is not None or cpu is not None:
        require(samples is not None and cpu is not None and 0 <= cpu < math.inf and
                samples > 0 and changes <= samples, "invalid timer helper statistics")
    return dict(series=path.stem, phase=phase, namespace=worker.get("namespace"), iface=worker["iface"],
                original_us=worker["original_us"], seconds=round(elapsed, 4), changes=changes,
                changes_per_s=round(changes/elapsed, 3), samples=samples,
                samples_per_s=round(samples/elapsed, 3) if samples else None, cpu_seconds=cpu,
                cpu_pct=round(100*cpu/elapsed, 4) if cpu is not None else None,
                **{f"seconds_at_{timer}us": spent[timer] for timer in sorted(spent)})


def timer_trials(path, reader):
    # Validate the traffic and both timer restorations before reporting
    # costs. Keep one row per helper rather than counting a long-lived
    # worker once for every workload in the same pass.
    records = list(reader(path))
    require(records, "no completed trials")
    if reader in (request_trials, tuning_trials):
        events = (json.loads(line) for line in path.read_text().splitlines() if line.lstrip().startswith("{"))
        helpers = [e for e in events if e.get("kind") == "adaptive"]
        passes = 2 if records[0].get("comparison") == "window" else 1
        require(len(helpers) == 2*passes, "expected two timer helpers per adaptive guest pass")
        for i in range(passes):
            pair = helpers[2*i:2*i+2]
            if any("namespace" in e for e in pair):
                require({e.get("namespace") for e in pair} == {"left", "right"}, "missing guest timer helper")
            for worker in pair:
                yield timer_cost(path, i+1, worker)
        return
    found = False
    for _, _, events, pair, adaptive in phases(path, checks=reader is check_trials):
        if adaptive:
            found = True
            for event in events:
                if event["kind"] == "adaptive":
                    yield timer_cost(path, pair or 1, event)
    require(found, "no adaptive timer measurements")


def timer_summary(rows):
    print("series pass namespace interface seconds changes/s samples/s CPU_%  timer_us=seconds")
    for r in rows:
        times = (f"{k.removeprefix('seconds_at_')}={v:g}" for k, v in r.items() if k.startswith("seconds_at_"))
        print(r["series"], r["phase"], r["namespace"] or "-", r["iface"], f"{r['seconds']:.3f}",
              f"{r['changes_per_s']:.2f}", r["samples_per_s"] or "-",
              f"{r['cpu_pct']:.3f}" if r["cpu_pct"] is not None else "-", *times)


def queue_trials(path):
    rows = guest_rows(path, "QUEUE ")
    require([(r["timer"], r["iteration"]) for r in rows] ==
            [(t, i) for t in (400, 40, 5) for i in range(12)], "missing queue test")
    require(len({(r["kernel"], r["frames"], r.get("mtu")) for r in rows}) == 1, "mixed log")
    for r in rows:
        mtu = queue_mtu(r)
        require(mtu in QUEUE_CASES and r["frames"] in QUEUE_CASES[mtu][1], "unknown queue profile")
        if "max_packed" in r:
            require(0 < r["max_packed"] <= fitting_frames(mtu, QUEUE_CASES[mtu][0], r["frames"]),
                    "impossible packet count in a transfer")
        expected = QUEUE_CASES[mtu][2]
        require(r["offered"] == r["received"] + r["missing"] == expected and
                r["held"] > 0 and r["drops"] == r["missing"], "unexplained frame count")
    return rows


def queue_mtu(row):
    # Older queue logs predate the additional 10-frame workloads.
    return row.get("mtu", 8178 if row["frames"] in (7, 40) else 1500)


def queue_summary(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[(r["kernel"], queue_mtu(r), r["frames"], r["timer"])].append(r)
    print("kernel                      MTU frames  timer_us  offered  missing   drops  max_packed  peak_BQL_bytes")
    for (kernel, mtu, limit, timer), group in sorted(groups.items()):
        inflight = [r["bql_inflight"] for r in group if "bql_inflight" in r]
        peak = max(inflight) if inflight else "-"
        packed = max((r["max_packed"] for r in group if "max_packed" in r), default="-")
        print(f"{kernel:25s} {mtu:5} {limit:6} {timer:9}",
              *(f"{sum(r[k] for r in group):7}" for k in ("offered", "missing", "drops")),
              f"{packed:>11} {peak:>15}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--csv", action="store_true")
    guest = parser.add_mutually_exclusive_group()
    guest.add_argument("--queues", action="store_true", help="read vm-test-queues logs")
    guest.add_argument("--tuning", action="store_true", help="read vm-test-tuning logs")
    guest.add_argument("--requests", action="store_true", help="read TCP request timings from vm-test-tuning")
    guest.add_argument("--checks", action="store_true", help="read check.py --compare-adaptive request pairs")
    parser.add_argument("--timers", action="store_true", help="show timer changes, CPU cost and time at each setting")
    args = parser.parse_args()
    reader, display = trials, summary
    if args.queues:
        reader, display = queue_trials, queue_summary
    if args.tuning:
        reader, display = tuning_trials, tuning_summary
    if args.requests:
        reader, display = request_trials, request_summary
    if args.checks:
        reader, display = check_trials, check_summary
    if args.timers:
        if args.queues:
            parser.error("queue tests use fixed timers")
        reader, display = partial(timer_trials, reader=reader), timer_summary
    rows = []
    for path in args.files:
        try:
            rows.extend(reader(path))
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            sys.exit(f"Cannot report {path}. {exc}")
    if args.csv:
        if reader is queue_trials and any("mtu" in r for r in rows):
            for r in rows:
                r["mtu"] = queue_mtu(r)
        fields = list(dict.fromkeys(key for r in rows for key in r))
        if reader is trials and not any(r["ping_ms"] for r in rows):
            # Keep the original columns first. Historical NCM captures
            # already contain both transmitters' counters.
            fields = fields[:fields.index("ip_version")] + [
                k for k in fields if k.startswith(("fwd_tx_", "rev_tx_"))]
        writer = csv.DictWriter(sys.stdout, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    else:
        display(rows)
