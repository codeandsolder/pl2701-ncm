"""Verify independent simultaneous IPv4 and IPv6 TCP streams on the two cable ends."""
import argparse
from contextlib import ExitStack, redirect_stdout
import json
import os
from pathlib import Path
import random
import select
import socket
import subprocess as sp
import sys
import time

from bench import (REPLIES, REQUEST_MS, child, compare_timers, emit, latency, responder, snapshot, test_link,
                   timings, tuning_arguments)
from fixture import command, ns, require

BURSTS = (*REPLIES, 262144, 1048576, 4194304)
GAP_MS = 35
FOLLOWUP_MS = (0, 1, 3, 5, 8, 12, 20)
DOWNLOADS = BURSTS[-3:]


def ready(receiver):
    # Start all four traffic flows together, even when starting a Python
    # process in an emulated guest takes longer than the UDP timeout.
    if sys.argv[-1] == "--sync":
        print("ready", flush=True)
        require(sys.stdin.readline() == "go\n", "traffic start cancelled")
    elif receiver:
        print("ready", flush=True)


def receive_into(sock, data):
    view = memoryview(data)
    while view:
        n = sock.recv_into(view)
        require(n, "unexpected end of TCP stream")
        view = view[n:]
    return data


def receive(sock, size):
    return receive_into(sock, bytearray(size))


def stream(mode, host, length, seed):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    endpoint = (host, 27000 + seed)
    with ExitStack() as stack:
        sock = stack.enter_context(socket.socket(family, socket.SOCK_STREAM))
        sock.settimeout(8)
        if mode == "rx":
            sock.bind(endpoint)
            sock.listen(1)
        ready(mode == "rx")
        if mode == "rx":
            sock = stack.enter_context(sock.accept()[0])
            sock.settimeout(8)
        else:
            sock.connect(endpoint)
        # Unique sequence and boundary per block. The peer builds the same blocks
        # independently, including an odd-sized tail and short initial writes.
        rng = random.Random(seed)
        # Reuse the two buffers. Only the sequence number and the length
        # change. startswith compares the exact slice without copying it.
        template = bytearray(rng.randbytes(1024 * 1024))
        payload = memoryview(template)
        if mode == "rx":
            received = bytearray(len(template))
            target = memoryview(received)
        start = time.monotonic()
        left = length
        index = 0
        while left:
            size = min(left, (1, 7, 37, 512, 1024, 4095, 65537)[index] if index < 7
                       else len(template) - (index % 127))
            template[:8] = index.to_bytes(8, "little")
            expected = payload[:size]
            if mode == "tx":
                sock.sendall(expected)
            else:
                receive_into(sock, target[:size])
                require(received.startswith(expected), f"mismatch at block {index}")
            index += 1
            left -= size
        if mode == "tx":
            sock.shutdown(socket.SHUT_WR)
        else:
            require(not sock.recv(1), "data beyond requested end")
        print(f"{mode} {host} {length} bytes in {time.monotonic()-start:.3f}s")


def datagrams(mode, host, mtu, seed):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    maximum = mtu - (48 if family == socket.AF_INET6 else 28)
    endpoint = (host, 28000 + seed)
    rng = random.Random(seed)
    # Linux reserves NTH16 + NDP16 with a terminator. Include two bytes
    # of alignment, Ethernet, IP and UDP for each firmware profile.
    sizes = {0, 1, 7, 37, 64, 128, 511, 512, 513, maximum-1, maximum}
    for entries in (1, 2, 4, 7, 10, 12, 40):
        prefix = 12 + 8 + 4*(entries+1) + 2 + 14 + (mtu-maximum)
        for boundary in range(512, maximum+prefix+1, 512):
            sizes.update(range(boundary-prefix-1, boundary-prefix+2))
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        sock.settimeout(4)
        if mode == "echo":
            sock.bind(endpoint)
        else:
            sock.connect(endpoint)
        ready(mode == "echo")
        for size in sorted(s for s in sizes if 0 <= s <= maximum):
            pkt = rng.randbytes(size)
            if mode == "echo":
                got, peer = sock.recvfrom(65535)
                require(got == pkt, f"invalid UDP request ({size} bytes)")
                require(sock.sendto(got, peer) == size, "short UDP echo")
            else:
                require(sock.send(pkt) == size and sock.recv(65535) == pkt,
                        f"invalid UDP response ({size} bytes)")
        if mode != "echo":
            print(f"UDP from zero to {maximum} payload bytes returned intact via {host}")


def exchanges(count, burst, probe=None):
    if probe:
        for i in range(-2, count):
            yield i, probe
    elif burst:
        # Alternate size order. Two complete passes warm the connection.
        for i in range(-2, count):
            for size in reversed(BURSTS) if i % 2 else BURSTS:
                yield i, size
    else:
        for size in REPLIES:
            for i in range(-8, count):
                yield i, size


def followup_schedule(count):
    """Keep the gaps independent of test order and identical at both ends."""
    rng = random.Random(1376)
    gaps = list(FOLLOWUP_MS)
    for i in range(-2, count):
        rng.shuffle(gaps)
        for gap in gaps:
            yield i, gap


def followups(sock, server, count, size):
    """Time a short reply as the driver switches back from a bulk transfer."""
    samples = {gap: [] for gap in FOLLOWUP_MS}
    if not server:
        body = bytearray(size)
        reply = bytearray(4096)
    for i, gap in followup_schedule(count):
        prefix = (i+2).to_bytes(4, "big") + gap.to_bytes(4, "big") + bytes(52)
        download = prefix + size.to_bytes(4, "big")
        query = prefix + (4096).to_bytes(4, "big")
        large = download * (size//64)
        small = query * 64
        if server:
            require(receive(sock, 64) == download, "wrong download request")
            sock.sendall(large)
            require(receive(sock, 64) == query, "wrong follow-up request")
            sock.sendall(small)
            continue
        time.sleep(.025)
        start = time.perf_counter_ns()
        sock.sendall(download)
        data = receive_into(sock, body)
        done = time.perf_counter_ns()
        if gap:
            time.sleep(gap/1000)
        sent = time.perf_counter_ns()
        sock.sendall(query)
        answer = receive_into(sock, reply)
        end = time.perf_counter_ns()
        # Comparing megabytes here keeps that work outside the requested gap.
        require(data == large and answer == small, "wrong download or follow-up reply")
        if i >= 0:
            samples[gap].append(((done-start)/1e6, (sent-done)/1e6, (end-sent)/1e6))
    if not server:
        for gap, values in samples.items():
            bulk, actual, replies = zip(*values, strict=True)
            # A faster file can leave a slower reply behind. Pair the
            # two waits before computing percentiles. Exclude think time.
            combined = timings(file+reply for file, _, reply in values)
            yield dict(download_bytes=size, reply_bytes=4096, gap_ms=gap, ms=timings(replies),
                       elapsed_gap_ms=timings(actual), download_ms=timings(bulk), combined_ms=combined)


def transactions(server, host, count, burst=False, probe=None, download=None):
    """One outstanding request on a persistent connection, no Nagle delay."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    address = (host, 29000)
    with ExitStack() as stack:
        sock = stack.enter_context(socket.socket(family, socket.SOCK_STREAM))
        sock.settimeout(4)
        if server:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(address)
            sock.listen(1)
            ready(True)
            sock = stack.enter_context(sock.accept()[0])
            sock.settimeout(4)
        else:
            sock.connect(address)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if download:
            for row in followups(sock, server, count, download):
                print(json.dumps(dict(host=host, **row)))
            return
        if probe and not server:
            ready(False)
        sizes = (probe,) if probe else BURSTS if burst else REPLIES
        samples = {size: [] for size in sizes}
        # Exclude allocation and zeroing from the timed round trips.
        if not server:
            buffers = {size: bytearray(size) for size in sizes}
        missed_slots = 0
        scheduled = []
        period = REQUEST_MS * 1_000_000
        for index, size in exchanges(count, burst, probe):
            request = index.to_bytes(4, "big", signed=True) + size.to_bytes(4, "big") + bytes(56)
            reply = request * (size//64)
            if server:
                require(receive(sock, 64) == request, "wrong request")
                sock.sendall(reply)
            else:
                if burst:
                    time.sleep(GAP_MS/1000)
                if probe and index >= 0:
                    # Measure both the round trip and how long a caller
                    # waits if a previous request or CPU load delayed it.
                    if index == 0:
                        first = time.perf_counter_ns()
                    due = first + index*period
                    delay = due - time.perf_counter_ns()
                    if delay > 0:
                        time.sleep(delay/1e9)
                start = time.perf_counter_ns()
                sock.sendall(request)
                got = receive_into(sock, buffers[size])
                end = time.perf_counter_ns()
                require(got == reply, "wrong reply")
                if index >= 0:
                    samples[size].append((end-start)/1e6)
                    if probe:
                        missed_slots += start >= due+period
                        scheduled.append((end-due)/1e6)
        if not server:
            for size, values in samples.items():
                row = dict(host=host, reply_bytes=size, gap_ms=GAP_MS if burst else 0, ms=timings(values))
                if probe:
                    row.update(interval_ms=REQUEST_MS, late=missed_slots, scheduled_ms=timings(scheduled),
                               deadline_misses=sum(value >= REQUEST_MS for value in scheduled))
                print(json.dumps(row))


def request_test(src, dst, ip, count, burst=False, *, download=None):
    mode = ("--after", str(download)) if download else ("--burst" if burst else "--continuous",)
    args = (ip, str(count), *mode)
    with responder(src, dst, *args) as client:
        gaps = (count+2)*len(BURSTS)*GAP_MS/1000 if burst else 0
        if download:
            gaps = (count+2) * sum(25+g for g in FOLLOWUP_MS)/1000
        result = command(*client, timeout=30+gaps)
        rows = [json.loads(line) for line in result.splitlines()]
        if download:
            require(tuple(r["gap_ms"] for r in rows) == FOLLOWUP_MS and
                    all(r["download_bytes"] == download and r["reply_bytes"] == 4096 and
                        r["ms"]["n"] == r["download_ms"]["n"] == r["elapsed_gap_ms"]["n"] ==
                        r["combined_ms"]["n"] == count
                        for r in rows), "incomplete follow-up test")
        else:
            require(tuple(r["reply_bytes"] for r in rows) == (BURSTS if burst else REPLIES) and
                    all(r["ms"]["n"] == count for r in rows), "incomplete TCP request test")
        return rows


def request_cases(options, index):
    """Same direction and workload order within a pair, reversed for the next pair."""
    cases = []
    for source, host in enumerate(("192.0.2.2", "fd27:1::1")):
        if options["requests"]:
            cases.append((source, host, options["requests"], False, None))
        if options["bursts"]:
            cases.append((source, host, options["bursts"], True, None))
        if options["followups"]:
            cases.append((source, host, options["followups"], False, options["download_kib"]*1024))
    return cases[::-1] if index % 2 else cases


def requests(names, ifaces, opt):
    def run(index):
        for src, ip, count, burst, download in request_cases(vars(opt), index):
            for row in request_test(names[src], names[1-src], ip, count, burst, download=download):
                if opt.compare_adaptive:
                    emit("request", **row)
                else:
                    print("TCP follow-up" if download else "TCP request", json.dumps(row))

    if opt.compare_adaptive:
        emit("fixture", args=vars(opt), kernel=os.uname().release, namespaces=names, ifaces=ifaces)
        compare_timers(names, ifaces, opt.repeat, run)
    else:
        run(0)


def check(opt):
    require(1280 <= opt.mtu <= 8178, "expected MTU between 1280 and 8178 for IPv6 and NCM")
    if opt.self_test:
        opt.driver = "veth"
    with test_link(opt) as (names, ifaces):
        requests(names, ifaces, opt)
        # Keep the paired log machine-readable. Verify both streams once
        # with the original timers after all timing comparisons finish.
        with redirect_stdout(sys.stderr if opt.compare_adaptive else sys.stdout):
            traffic(names, ifaces, opt.mtu, opt.mib * 1024 * 1024)
    if opt.compare_adaptive:
        emit("verified")


def traffic(names, ifaces, mtu, size):
    a, b = names
    pairs = ((a, b, "192.0.2.2", 3), (b, a, "fd27:1::1", 7))
    for src, _, ip, _ in pairs:
        size_arg = str(mtu - (48 if ":" in ip else 28))
        pings = command(*ns(src, "ping", "-n", "-c", "4", "-W", "1", "-i", ".1",
                            "-s", size_arg, "-M", "do", ip))
        require(not latency(pings)["lost"], pings)
    before = snapshot(names, ifaces)
    with ExitStack() as stack:
        processes = []
        for mode in ("echo", "rx", "udp", "tx"):
            for src, dst, ip, seed in pairs:
                receiver = mode in ("rx", "echo")
                amount = mtu if mode in ("udp", "echo") else size+seed
                command_line = ns(dst if receiver else src, sys.executable, "-B",
                                  str(Path(__file__).resolve()), mode, ip, str(amount), str(seed), "--sync")
                proc = stack.enter_context(child(*command_line, stdin=sp.PIPE))
                processes.append(proc)
        for proc in processes:
            require(select.select([proc.stdout], [], [], 20)[0] and proc.stdout.readline().strip() == "ready",
                    "traffic peer failed to start")
        for proc in processes:
            proc.stdin.write("go\n")
            proc.stdin.flush()
        for proc in processes:
            msg = proc.communicate(timeout=120)[0]
            require(proc.returncode == 0, "peer failed")
            if msg:
                print(msg.rstrip())
    after = snapshot(names, ifaces)
    for iface, first, last in zip(ifaces, before, after, strict=True):
        for direction in ("rx", "tx"):
            d = {k: v-first["net"][direction][k] for k, v in last["net"][direction].items()}
            print(iface, direction, json.dumps(d))
            require(d["bytes"] >= size and not d["errors"], "network device error")


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("tx", "rx"):
        stream(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    elif len(sys.argv) > 1 and sys.argv[1] in ("udp", "echo"):
        datagrams(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    elif len(sys.argv) > 1 and sys.argv[1] in ("respond", "request"):
        probe = int(sys.argv[5]) if sys.argv[4] == "--probe" else None
        download = int(sys.argv[5]) if sys.argv[4] == "--after" else None
        require(probe is None or probe in REPLIES, "unexpected reply size")
        require(download is None or download in DOWNLOADS, "unexpected download size")
        transactions(sys.argv[1] == "respond", sys.argv[2], int(sys.argv[3]),
                     sys.argv[4] == "--burst", probe, download)
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--driver", choices=["rndis_host", "cdc_ncm"], default="cdc_ncm")
        parser.add_argument("--mtu", type=int, default=1500)
        parser.add_argument("--mib", type=int, default=512)
        parser.add_argument("--repeat", type=int, default=1, help="pairs for --compare-adaptive")
        parser.add_argument("--requests", type=int, default=0, help="timed 64-byte TCP requests per reply size")
        parser.add_argument("--bursts", type=int, default=0, help="TCP transfers per size after 35 ms idle gaps")
        parser.add_argument("--followups", type=int, default=0,
                            help="4 KiB replies per gap, 0 to 20 ms after a download")
        parser.add_argument("--download-kib", type=int, choices=[size//1024 for size in DOWNLOADS],
                            help="size of each download for --followups, default 4096 KiB")
        tuning_arguments(parser)
        parser.add_argument("--self-test", action="store_true", help="use two private veth interfaces")
        args = parser.parse_args()
        require(0 < args.mib <= 8192, "expected 1..8192 MiB")
        require(args.repeat > 0 and (args.compare_adaptive or args.repeat == 1),
                "use --compare-adaptive for multiple request pairs")
        require(not args.compare_adaptive or args.requests or args.bursts or args.followups,
                "--compare-adaptive needs --requests, --bursts or --followups")
        require(0 <= args.requests <= 1000, "expected 0..1000 requests")
        require(0 <= args.bursts <= 50, "expected 0..50 bursts per reply size")
        require(0 <= args.followups <= 50, "expected 0..50 replies per gap")
        require(args.followups or not args.download_kib, "--download-kib requires --followups")
        args.download_kib = args.download_kib or 4096
        check(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError) as exc:
        sys.exit(f"Check failed. {exc}")
