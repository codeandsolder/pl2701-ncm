"""Test unconfigured IPv6 link-local traffic with the stock Linux network stack."""
from contextlib import contextmanager, ExitStack
import argparse
import json
import os
import time

from bench import latency
from fixture import command, exclusive, isolated, ns, require


def link_local(name, iface):
    data = json.loads(command("ip", "-n", name, "-j", "-6", "address", "show",
                              "scope", "link", "dev", iface))
    return next((a["local"] for nic in data for a in nic["addr_info"]
                 if not a.get("tentative") and not a.get("dadfailed")), None)


def test(names, ifaces):
    for _ in range(60):
        addresses = [link_local(n, dev) for n, dev in zip(names, ifaces)]
        if all(addresses):
            break
        time.sleep(.1)
    else:
        raise RuntimeError("no usable automatic IPv6 link-local addresses")
    require(addresses[0] != addresses[1], "duplicate link-local addresses")
    for i, (n, dev) in enumerate(zip(names, ifaces)):
        result = command(*ns(n, "ping", "-6", "-W", "1", "-i", ".1",
                             "-n", "-c", "10", f"{addresses[1-i]}%{dev}"))
        rtt = latency(result)
        require(not rtt["lost"], result)
        print(f"{dev} reached the peer over IPv6 link-local, mean {rtt['mean']:.3f} ms")


@contextmanager
def virtual_pair(mtu=None):
    """Smoke test only. The veth devices live entirely inside private namespaces."""
    names = [f"pl27-selftest-{os.getpid()}-{i}" for i in range(2)]
    ifaces = ["pltest0", "pltest1"]
    with ExitStack() as stack:
        for name in names:
            command("ip", "netns", "add", name)
            stack.callback(command, "ip", "netns", "del", name)
        command("ip", "-n", names[0], "link", "add", ifaces[0], "type", "veth",
                "peer", "name", ifaces[1], "netns", names[1])
        for i, (name, iface) in enumerate(zip(names, ifaces), 1):
            if mtu is not None:
                command("ip", "-n", name, "link", "set", iface, "mtu", str(mtu))
                command("ip", "-n", name, "addr", "add", f"192.0.2.{i}/30", "dev", iface)
                command("ip", "-n", name, "addr", "add", f"fd27:1::{i}/64", "dev", iface, "nodad")
            command("ip", "-n", name, "link", "set", iface, "up")
        yield names, ifaces


if __name__ == "__main__":
    os.environ["LC_ALL"] = "C"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="use two private veth interfaces")
    args = parser.parse_args()
    with exclusive(), (virtual_pair() if args.self_test else isolated("cdc_ncm", addressing=False)) as pair:
        test(*pair)
