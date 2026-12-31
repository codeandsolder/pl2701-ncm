"""Access only the paired idle JUC500 on the development bench."""
from contextlib import contextmanager, ExitStack
from errno import EADDRINUSE
from pathlib import Path
import hashlib
import json
import os
import signal
import socket
import subprocess as sp
import time

USB = Path("/sys/bus/usb/devices")
PATHS = ("4-1", "6-1")
SERIAL_HASH = "4805daa1581cd5229ddbda82ca932d5677807171335c5c2a18973ff1cff3aedb"


@contextmanager
def exclusive():
    """Prevent competing operations on the same physical pair from this host."""
    with socket.socket(socket.AF_UNIX) as lock:
        try:
            lock.bind("\0pl2701-ncm." + SERIAL_HASH)
        except OSError as exc:
            if exc.errno == EADDRINUSE:
                raise RuntimeError("another cable operation holds the test lock") from exc
            raise RuntimeError(f"cannot acquire the cable test lock. {exc}") from exc
        # A termination or terminal hangup must unwind the namespaces,
        # temporary driver settings and any disabled USB ports.
        def terminate(signum, frame):
            raise SystemExit(128+signum)

        with ExitStack() as cleanup:
            for sig in (signal.SIGTERM, signal.SIGHUP):
                old = signal.signal(sig, terminate)
                cleanup.callback(signal.signal, sig, old)
            yield


def read(base, name):
    return (base / name).read_text().strip()


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def command(*args, timeout=10, check=True):
    return sp.run(args, text=True, stdout=sp.PIPE, check=check, timeout=timeout).stdout


def device(path):
    require(path in PATHS, "unexpected physical port")
    dev = USB / path
    require(dev.exists(), f"{path} missing from USB. Check both plugs with tools/fixture.py")
    identity = tuple(read(dev, key) for key in ("idVendor", "idProduct", "speed"))
    serial_hash = hashlib.sha256(read(dev, "serial").encode()).hexdigest()
    require(identity == ("0711", "7500", "5000") and serial_hash == SERIAL_HASH,
            f"{path} identity or speed changed")
    return dev


def interface(control):
    interfaces = list((control / "net").glob("*"))
    require(len(interfaces) == 1, f"{control.name} expected one network interface here, found {len(interfaces)}")
    return interfaces[0]


def cached_pair():
    """Inspect Linux's cached identities and bindings without sending a USB request."""
    drivers = []
    for path in PATHS:
        if not (USB / path).exists():
            print(path, "missing from USB")
            continue
        try:
            device(path)
            control = USB / f"{path}:1.0"
            driver = control / "driver"
            if not driver.exists():
                print(path, "5000M, no network driver bound")
                continue
            name = driver.resolve(strict=True).name
            print(path, "5000M", name, interface(control).name)
            drivers.append(name)
        except (OSError, RuntimeError) as exc:
            print(path, str(exc))
    return drivers in (["rndis_host"] * 2, ["cdc_ncm"] * 2)


def netdev(path, expected=None):
    device(path)
    base = USB / f"{path}:1.0"
    driver = (base / "driver").resolve().name
    require(driver in ("rndis_host", "cdc_ncm") and (expected is None or expected == driver),
            f"{path} unexpected driver {driver}")
    iface = interface(base)
    data, = json.loads(command("ip", "-j", "addr", "show", "dev", iface.name))
    require("master" not in data and all(a["scope"] == "link" and a["family"] == "inet6"
                                        for a in data.get("addr_info", [])),
            f"{iface.name} has an active network configuration")
    for family in ("-4", "-6"):
        require(not command("ip", family, "route", "show", "default", "dev", iface.name),
                f"{iface.name} carries a default route")
    return iface.name, driver, "UP" in data["flags"], data["mtu"]


def ns(nsname, *args):
    return ("ip", "netns", "exec", nsname, *args)


def restore(nsname, iface, up, mtu):
    # A disconnected cable will already have removed the netdev.
    if command("ip", "-n", nsname, "-o", "link", "show", "dev", iface, check=False):
        command("ip", "-n", nsname, "link", "set", iface, "down")
        command("ip", "-n", nsname, "link", "set", iface, "mtu", str(mtu))
        command("ip", "-n", nsname, "address", "flush", "dev", iface)
        command("ip", "-n", nsname, "link", "set", iface, "netns", str(os.getpid()))
        if up:
            command("ip", "link", "set", iface, "up")


@contextmanager
def isolated(driver, mtu=1500, addressing=True):
    """Place the two physical ends in separate network stacks, then return them."""
    ports = [netdev(path, driver) for path in PATHS]
    names = [f"pl27-{os.getpid()}-{i}" for i in range(2)]
    with ExitStack() as stack:
        for i, (name, (iface, _, up, old_mtu)) in enumerate(zip(names, ports, strict=True), 1):
            command("ip", "netns", "add", name)
            stack.callback(command, "ip", "netns", "del", name)
            command("ip", "link", "set", iface, "netns", name)
            stack.callback(restore, name, iface, up, old_mtu)
            command("ip", "-n", name, "link", "set", "lo", "up")
            command("ip", "-n", name, "link", "set", iface, "mtu", str(mtu), "up")
            if addressing:
                command("ip", "-n", name, "addr", "add", f"192.0.2.{i}/30", "dev", iface)
                command("ip", "-n", name, "addr", "add", f"fd27:1::{i}/64", "dev", iface, "nodad")
        for _ in range(60):
            if all("LOWER_UP" in command("ip", "-n", n, "-o", "link", "show", "dev", p[0])
                   for n, p in zip(names, ports, strict=True)):
                break
            time.sleep(.1)
        else:
            raise RuntimeError("no carrier on both ends")
        yield names, [p[0] for p in ports]


if __name__ == "__main__":
    raise SystemExit(0 if cached_pair() else 1)
