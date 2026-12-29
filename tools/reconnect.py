"""Exercise one-sided SuperSpeed loss and recovery on the idle pair."""
import argparse
from pathlib import Path
import time

from autolink import test as autolink
from check import traffic
from fixture import PATHS, exclusive, isolated, netdev, read, require
from ports import disconnected, preflight


def interface(path):
    name, _, up, _ = netdev(path, "cdc_ncm")
    require(up, f"{name} must be administratively up to test carrier")
    return Path("/sys/class/net") / name


def wait(peer, target):
    start = time.monotonic()
    while time.monotonic() - start < 6:
        if read(peer, "carrier") == target:
            return 1000*(time.monotonic()-start)
        time.sleep(.005)
    raise RuntimeError(f"{peer.name} did not reach carrier {target}")


def test(path, mib):
    preflight()
    peer = interface(PATHS[1-PATHS.index(path)])
    index = read(peer, "ifindex")
    original = interface(path)
    mac = read(original, "address")
    wait(peer, "1")
    wait(original, "1")
    with disconnected(path):
        delay = wait(peer, "0")
        time.sleep(.5)
        require(read(peer, "carrier") == "0", "spurious link")
        print(f"{peer.name} down after {delay:.1f} ms from port disable completion", flush=True)
    require(read(peer, "ifindex") == index, "peer also re-enumerated")
    restored = interface(path)
    require(read(restored, "address") == mac, "MAC changed")
    for iface in (peer, restored):
        wait(iface, "1")
    with isolated("cdc_ncm", addressing=False) as pair:
        autolink(*pair)
    with isolated("cdc_ncm") as pair:
        traffic(*pair, 1500, mib*1024*1024)
    print(f"{path} restored with stable MAC and bidirectional traffic", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", choices=PATHS, help="test this port only, default each in turn")
    parser.add_argument("--mib", type=int, default=64)
    args = parser.parse_args()
    require(1 <= args.mib <= 8192, "expected 1..8192 MiB")
    with exclusive():
        for path in ((args.port,) if args.port else PATHS):
            test(path, args.mib)
