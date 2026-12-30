"""Verify independent simultaneous IPv4 and IPv6 TCP streams on the two cable ends."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import random
import socket
import sys
import time

from bench import child, latency, snapshot, tuning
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


def datagrams(mode, host, mtu, seed):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    maximum = mtu - (48 if family == socket.AF_INET6 else 28)
    endpoint = (host, 28000 + seed)
    rng = random.Random(seed)
    # Linux reserves NTH16 + NDP16 with a terminator. Include two bytes
    # of alignment, Ethernet, IP and UDP for the three firmware profiles.
    sizes = {0, 1, 7, 37, 64, 128, 511, 512, 513, maximum-1, maximum}
    for entries in (10, 12, 40):
        prefix = 12 + 8 + 4*(entries+1) + 2 + 14 + (mtu-maximum)
        for boundary in range(1024, maximum+prefix+1, 1024):
            sizes.update(range(boundary-prefix-1, boundary-prefix+2))
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        sock.settimeout(4)
        if mode == "echo":
            sock.bind(endpoint)
            print("ready", flush=True)
        else:
            sock.connect(endpoint)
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


def check(driver, mtu, size, self_test):
    from autolink import virtual_pair
    require(1280 <= mtu <= 8178, "expected MTU between 1280 and 8178 for IPv6 and NCM")
    with (virtual_pair(mtu) if self_test else isolated(driver, mtu)) as (names, ifaces):
        traffic(names, ifaces, mtu, size)


def traffic(names, ifaces, mtu, size):
    a, b = names
    pairs = ((a, b, "192.0.2.2", 3), (b, a, "fd27:1::1", 7))
    for src, dst, ip, seed in pairs:
        size_arg = str(mtu - (48 if ":" in ip else 28))
        pings = command(*ns(src, "ping", "-n", "-c", "4", "-W", "1", "-i", ".1",
                            "-s", size_arg, "-M", "do", ip))
        require(not latency(pings)["lost"], pings)
    before = snapshot(names, ifaces)
    with ExitStack() as stack:
        processes = []
        for mode in ("echo", "udp", "rx", "tx"):
            for src, dst, ip, seed in pairs:
                receiver = mode in ("rx", "echo")
                amount = mtu if mode in ("udp", "echo") else size+seed
                command_line = ns(dst if receiver else src, sys.executable, "-B",
                                  str(Path(__file__).resolve()), mode, ip, str(amount), str(seed))
                proc = stack.enter_context(child(*command_line))
                if receiver:
                    require(proc.stdout.readline().strip() == "ready", "receiver failed")
                processes.append(proc)
        for proc in processes:
            msg = proc.communicate(timeout=120)[0]
            require(proc.returncode == 0, "peer failed")
            if msg:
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
    elif len(sys.argv) > 1 and sys.argv[1] in ("udp", "echo"):
        datagrams(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--driver", choices=["rndis_host", "cdc_ncm"], default="cdc_ncm")
        parser.add_argument("--mtu", type=int, default=1500)
        parser.add_argument("--mib", type=int, default=512)
        parser.add_argument("--full-ntb", action="store_true", help="use both verified receive limits for TX")
        parser.add_argument("--self-test", action="store_true", help="use two private veth interfaces")
        parser.set_defaults(tx_timer_usecs=None, min_tx_pkt=None)
        args = parser.parse_args()
        require(0 < args.mib <= 8192, "expected 1..8192 MiB")
        require(not args.full_ntb or (args.driver == "cdc_ncm" and not args.self_test),
                "full blocks need a physical NCM pair")
        with exclusive(), ExitStack() as stack:
            if args.full_ntb:
                stack.enter_context(tuning(args))
            check(args.driver, args.mtu, args.mib * 1024 * 1024, args.self_test)
