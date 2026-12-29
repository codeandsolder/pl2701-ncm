"""Verify independent simultaneous IPv4 and IPv6 TCP streams on the two cable ends."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import random
import socket
import sys
import time

from bench import child, snapshot
from fixture import command, exclusive, isolated, ns, require


def stream(mode, host, length, seed):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    endpoint = (host, 27000 + seed)
    with ExitStack() as stack:
        sock = stack.enter_context(socket.socket(family, socket.SOCK_STREAM))
        sock.settimeout(8)
        if mode == "rx":
            sock.bind(endpoint)
            sock.listen(1)
            print("ready", flush=True)
            sock = stack.enter_context(sock.accept()[0])
            sock.settimeout(8)
        else:
            sock.connect(endpoint)
        # Unique sequence and boundary per block. The peer builds the same blocks
        # independently, including an odd-sized tail and short initial writes.
        rng = random.Random(seed)
        template = rng.randbytes(1024 * 1024)
        start = time.monotonic()
        left = length
        index = 0
        while left:
            size = min(left, (1, 7, 37, 512, 1024, 4095, 65537)[index] if index < 7
                       else len(template) - (index % 127))
            expected = (index.to_bytes(8, "little") + template[8:size])[:size]
            if mode == "tx":
                sock.sendall(expected)
            else:
                got = bytearray(size)
                view = memoryview(got)
                while view:
                    n = sock.recv_into(view)
                    require(n, f"short stream at block {index}")
                    view = view[n:]
                require(got == expected, f"mismatch at block {index}")
            index += 1
            left -= size
        if mode == "tx":
            sock.shutdown(socket.SHUT_WR)
        else:
            require(not sock.recv(1), "data beyond requested end")
        print(f"{mode} {host} {length} bytes in {time.monotonic()-start:.3f}s")


def check(driver, mtu, size):
    with isolated(driver, mtu) as (names, ifaces):
        traffic(names, ifaces, mtu, size)


def traffic(names, ifaces, mtu, size):
    a, b = names
    command(*ns(a, "ping", "-4", "-c", "4", "-W", "1", "-i", ".1", "-s", str(mtu-28),
                "-M", "do", "192.0.2.2"))
    command(*ns(b, "ping", "-6", "-c", "4", "-W", "1", "-i", ".1", "-s", str(mtu-48),
                "-M", "do", "fd27:1::1"))
    before = snapshot(names, ifaces)
    with ExitStack() as stack:
        processes = []
        for mode in ("rx", "tx"):
            for src, dst, ip, seed in ((a, b, "192.0.2.2", 3), (b, a, "fd27:1::1", 7)):
                command_line = ns(dst if mode == "rx" else src, sys.executable, "-B",
                                  str(Path(__file__).resolve()), mode, ip, str(size+seed), str(seed))
                proc = stack.enter_context(child(*command_line))
                if mode == "rx":
                    require(proc.stdout.readline().strip() == "ready", "receiver failed")
                processes.append(proc)
        for proc in processes:
            msg = proc.communicate(timeout=120)[0]
            require(proc.returncode == 0, "peer failed")
            print(msg.rstrip())
    after = snapshot(names, ifaces)
    for iface, first, last in zip(ifaces, before, after):
        for direction in ("rx", "tx"):
            d = {k: v-first["net"][direction][k] for k, v in last["net"][direction].items()}
            print(iface, direction, json.dumps(d))
            require(d["bytes"] >= size and not d["errors"], "network device error")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("tx", "rx"):
        stream(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--driver", choices=["rndis_host", "cdc_ncm"], default="cdc_ncm")
        parser.add_argument("--mtu", type=int, default=1500)
        parser.add_argument("--mib", type=int, default=512)
        args = parser.parse_args()
        require(0 < args.mib <= 8192, "expected 1..8192 MiB")
        with exclusive():
            check(args.driver, args.mtu, args.mib * 1024 * 1024)
