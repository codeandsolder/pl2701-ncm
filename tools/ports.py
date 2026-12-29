"""Linux controls specific to the two empty-companion root ports on this bench."""
from contextlib import contextmanager
from pathlib import Path
import subprocess as sp
import time

from fixture import PATHS, USB, command, device, netdev, read, require


def roots(path):
    dev = device(path)
    bus = int(read(dev, "busnum"))
    ss = USB / f"{bus}-0:1.0/usb{bus}-port1"
    hs = (ss / "peer").resolve(strict=True)
    require((ss / "device").resolve() == dev.resolve() and hs.name == f"usb{bus-1}-port1" and
            not (hs / "device").exists() and (hs / "peer").resolve() == ss.resolve(),
            f"unexpected port pairing on {path}")
    for port in (ss, hs):
        require(read(port, "disable") == "0", f"{port} was disabled")
    return ss, hs


def preflight(paths=PATHS):
    nodes = []
    for path in paths:
        roots(path)
        dev = device(path)
        if (USB / f"{path}:1.0/driver").exists():
            netdev(path)
        bus, number = int(read(dev, "busnum")), int(read(dev, "devnum"))
        nodes.append(f"/dev/bus/usb/{bus:03}/{number:03}")
        for group in ("block", "hidraw", "scsi_generic"):
            for node in (Path("/sys/class") / group).glob("*"):
                if dev.resolve() not in node.resolve().parents:
                    continue
                filename = f"/dev/{node.name}"
                nodes.append(filename)
                if group == "block":
                    mounts = command("lsblk", "-nro", "MOUNTPOINTS", filename)
                    require(not mounts.strip() and not list((node / "holders").glob("*")),
                            f"storage in use on {path}")
    result = sp.run(["fuser", *nodes], capture_output=True, timeout=5)
    require(result.returncode == 1 and not result.stdout and not result.stderr,
            f"fixture busy or fuser error {result}")


def detach(paths=PATHS):
    expected = {0: ("rndis_host", "cdc_ncm"), 1: ("rndis_host", "cdc_ncm"),
                2: ("usb-storage",), 3: ("usbhid",), 4: ("usbhid",)}
    bindings = []
    for path in paths:
        device(path)
        for iface in sorted(USB.glob(f"{path}:1.*")):
            driver = iface / "driver"
            if driver.exists():
                name = driver.resolve().name
                i = int(iface.name.split(".")[-1])
                require(name in expected.get(i, ()), f"unexpected {name} on {iface.name}")
                bindings.append((driver, iface.name))
    for driver, iface in bindings:
        if driver.exists():  # unbinding control also releases the data interface
            (driver / "unbind").write_text(iface)
    time.sleep(.2)
    require(all(not d.exists() for d, _ in bindings), "driver still bound")


@contextmanager
def disconnected(path):
    ss, hs = roots(path)
    print(f"reenumerating {path}", flush=True)
    try:
        (hs / "disable").write_text("1")
        (ss / "disable").write_text("1")
        yield
    finally:
        try:
            (ss / "disable").write_text("0")
            time.sleep(1)
        finally:
            (hs / "disable").write_text("0")
    for _ in range(50):
        if (ss / "device/serial").exists():
            time.sleep(.6)
            dev = device(path)
            print(f"{path} now device {read(dev, 'devnum')}", flush=True)
            return
        time.sleep(.2)
    raise RuntimeError(f"{path} did not return at SuperSpeed")


def cycle(path):
    with disconnected(path):
        time.sleep(1)
