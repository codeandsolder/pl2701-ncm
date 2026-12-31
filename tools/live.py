"""Install and restore a RAM image on the dedicated V9b SuperSpeed cable."""
import argparse
import hashlib
from pathlib import Path
import time
from ports import cycle, preflight, detach

from fixture import PATHS, SERIAL_HASH, USB, device, exclusive, require
from image import build_image, ljmp, mac, regions, symbols
from lab import BUILD, OVERLAY, PATCH_SHA256, pair, reference

SLOTS = regions()
SKIP_CLASS = ljmp(0xe7fe)
DATA = tuple(k for k in SLOTS if k not in ("DISPATCH", "SETUP", "MAIN", "PADDING"))


def commit(port, name, old, new, *, reuse=False):
    area = SLOTS[name]
    require(len(old) == len(new) == area.stop-area.start, "wrong region size")
    if old == new:
        return
    port.state()
    port.verify(area.start, old)
    port.stage(0x1600, new, reuse=reuse)
    port.put(0x17ef, list(SLOTS).index(name))
    port.state()
    port.trigger(0xc1, 0xd1)
    port.verify(area.start, new)
    port.put(0x17f0, 0)
    port.state()
    print(f"{port.path} verified {name} ({len(new)} bytes)", flush=True)


def check_image(ports, image, directory=None):
    # Use the read-only page request only after identifying the linked
    # verifier and setup gate through the original 8-byte channel.
    code = symbols(directory / "active.map") if directory is not None else {}
    pages = "readback" in code
    for port in ports:
        port.state()
        if pages:
            for address in (SLOTS["SETUP"].start, code["setup_entry"], code["handle_setup"], code["readback"]):
                port.verify(address, image[address:address+8])
        port.verify(0xe000, image[0xe000:], pages=pages)
        print(f"{port.path} verified 8192 CODE bytes", flush=True)


def snapshot(ports, path):
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    p = ports[0]
    p.state()
    patch = p.read(0xe000, 8192)
    require(hashlib.sha256(patch).hexdigest() == PATCH_SHA256, "need the unmodified V9b lab patch")
    # The known digest verifies every byte from the first end. Reading
    # it again would add 1,024 requests to the shared control path.
    print(f"{p.path} verified 8192 CODE bytes", flush=True)
    check_image(ports[1:], bytes(0xe000) + patch)
    with path.open("xb") as file:
        file.write(patch)
    print(f"saved initial V9b patch to {path}")


def quiesce(ports):
    if len(ports) == 1:
        ports[0].solo()
    detach([p.path for p in ports])


def probe(ports, original, image):
    check_image(ports, original)
    port, peer = ports
    port.overlay(original[OVERLAY], image[OVERLAY])
    before = original[SLOTS["PADDING"]]
    require(before == bytes(8), "missing original padding")
    marker = bytes.fromhex("5aa5873c431d04c0")
    commit(port, "PADDING", before, marker)
    peer.verify(0xfff4, marker)
    commit(peer, "PADDING", marker, before)
    port.overlay(image[OVERLAY], original[OVERLAY])
    check_image(ports, original)


def status(ports):
    for port in ports:
        print(port.path, "cached configuration", (device(port.path) / "descriptors").read_bytes()[18:27].hex())
        for loc in (0x17e0, 0x17e8, 0x17f0, 0xfc00, 0xfe00, 0xfc88, 0xfe88, 0xfd30, 0xfd50,
                    0xfc40, 0xfe80, 0xfe40, 0xfc80):
            print(f"{loc:04x} {port.xdata(loc, 8).hex(' ')}")


def change(port, name, old, new):
    area = SLOTS[name]
    commit(port, name, old[area], new[area])


def install(ports, original, image, directory):
    check_image(ports, original)
    p = ports[0]
    for base in (0xfc40, 0xfe40, 0xfc80, 0xfe80):
        require(p.xdata(base+6, 2) == bytes([0, 0x20]), "primary endpoint in use")
    require(p.xdata(0xfd30, 2) == bytes([0, 4]), "non-default partition")
    quiesce(ports)
    p.overlay(original[OVERLAY], image[OVERLAY])
    p.stage(0x1700, bytes(0xe0))
    p.stage(0x17e0, bytes.fromhex(SERIAL_HASH)[:6] + bytes(9))
    area = SLOTS["DISPATCH"]
    commit(p, "DISPATCH", original[area], SKIP_CLASS)
    for name in DATA:
        change(p, name, original, image)
    change(p, "SETUP", original, image)
    commit(p, "DISPATCH", SKIP_CLASS, image[area])
    change(p, "MAIN", original, image)
    check_image(ports, image, directory)
    descriptors(ports, image, directory)


def parameter_region(old, image, previous, directory):
    """Only allow rate experiments that change one NCM parameter table."""
    first, last = (symbols(d / "active.map") for d in (previous, directory))
    if "readback" not in first or first != last or old == image:
        return None
    addr = first["params"]
    allowed = {addr+i for i in (4, 5, 16, 17, 26)}
    differences = {i for i, (a, b) in enumerate(zip(old, image, strict=True)) if a != b}
    if not differences <= allowed:
        return None
    for version in (old, image):
        table = version[addr:addr+28]
        if (table[:4] != bytes([28, 0, 1, 0]) or table[4:14] != table[16:26]
                or not 1 <= table[26] <= 40 or table[27]):
            return None
    return next((name for name in DATA if SLOTS[name].start <= addr and
                 addr+28 <= SLOTS[name].stop), None)


def switch(ports, original, old, image, previous, directory):
    name = parameter_region(old, image, previous, directory)
    if name is None:
        restore(ports, original, old, previous)
        install(ports, original, image, directory)
        return
    # One verified commit in the loader with interrupts masked. Code, active
    # hooks, MACs, FIFO allocation and the loader stay identical throughout.
    check_image(ports, old, previous)
    quiesce(ports)
    area = SLOTS[name]
    commit(ports[0], name, old[area], image[area], reuse=True)
    check_image(ports, image, directory)
    descriptors(ports, image, directory)


def descriptors(ports, image, directory):
    start = symbols(directory / "active.map")["ncm_config"]
    expected = image[start:start+112]
    macs = []
    for port in ports:
        for size in (9, 112, 255):
            cfg = port.descriptor(0x0200, 0, size)
            require(cfg == expected[:size], f"configuration mismatch {port.path} {cfg.hex()}")
        mac = port.descriptor(0x0304, 0x0409, 255)
        require(len(mac) == 26 and mac[:2] == bytes([26, 3]), f"bad MAC string {mac!r}")
        macs.append(mac[2:].decode("utf-16le"))
        print(f"{port.path} NCM descriptors verified, MAC {macs[-1]}", flush=True)
    valid_macs(macs)


def valid_macs(macs):
    seed = bytes.fromhex(SERIAL_HASH)[:6]
    expected = {mac(seed, port) for port in (0, 1)}
    require(len(set(macs)) == len(macs) and set(macs) <= expected,
            "unexpected or duplicate station address")


def check_binding(ports, image, directory):
    """Verify what Linux actually enumerated after switching configurations."""
    start = symbols(directory / "active.map")["ncm_config"]
    expected = image[start:start+112]
    for port in ports:
        path = port.path
        current = (device(path) / "descriptors").read_bytes()
        require(current[18:] == expected, f"{path} cached USB configuration is stale")
        interfaces = set(USB.glob(f"{path}:1.*"))
        control = USB / f"{path}:1.0"
        data = USB / f"{path}:1.1"
        require(interfaces == {control, data}, f"unexpected interfaces on {path}")
        # A transient SET_INTERFACE stall can leave both interfaces
        # unclaimed after probe. Retry the stock driver once, only on the
        # identified NCM configuration. Leave existing bindings alone.
        bind = USB.parent / "drivers/cdc_ncm/bind"
        if bind.is_file() and not any((d / "driver").is_symlink() for d in (control, data)):
            print(f"{path} retrying Linux cdc_ncm probe", flush=True)
            try:
                bind.write_text(control.name)
            except OSError:
                if (control / "driver").resolve().name != "cdc_ncm":
                    raise
        require((control / "driver").resolve().name == "cdc_ncm", f"{path} missing Linux cdc_ncm")
        iface, = (control / "net").iterdir()
        print(f"{path} bound cdc_ncm on {iface.name}", flush=True)


def stock_partition(port):
    """Restore the shared allocation with both network drivers stopped."""
    registers = port.xdata(0xfd30, 2)
    require(registers in (bytes([0, 0]), bytes([0, 4])), "unknown partition")
    if registers[1] == 4:
        return
    for addr, value in ((0xfd31, 4), (0xfd30, 5), (0xfd30, 10)):
        require(port.get(addr, 1, value) in (bytes([value]), bytes([0])), "partition write failed")
    port.verify(0xfd30, bytes([0, 4]), True)
    for base in (0xfc40, 0xfe40, 0xfc80, 0xfe80):
        port.verify(base+6, bytes([0, 0x20]), True)


def partial_image(ports, original, image):
    """Recognize only complete steps of this precise install/restore pair."""
    observed = original[:0xe000] + ports[0].read(0xe000, 8192)
    state = bytearray(original)
    state[OVERLAY] = image[OVERLAY]
    area = SLOTS["DISPATCH"]
    steps = [("DISPATCH", SKIP_CLASS)]
    steps.extend((name, image[SLOTS[name]]) for name in (*DATA, "SETUP"))
    steps.extend((("DISPATCH", image[area]), ("MAIN", image[SLOTS["MAIN"]])))
    if observed in (original, state):
        return observed
    for name, value in steps:
        state[SLOTS[name]] = value
        if state == observed:
            return observed
    raise RuntimeError("unrecognized RAM state, refusing recovery")


def recover(ports, original, image):
    """Only acknowledge a completed, identified step. Never replay a trigger."""
    observed = partial_image(ports, original, image)
    if len(ports) == 1:
        ports[0].solo()
    p = ports[0]
    selector, aux, latch = p.xdata(0x17f0, 3)
    require(not aux and not latch and selector in (0, 0x50, 0x52, 0xd1),
            "busy, latched or unknown loader state, cold disconnect required")
    for port in ports:
        port.state(selector)
        port.verify(0xe000, observed[0xe000:])
    if selector == 0xd1:
        index = p.xdata(0x17ef, 1)[0]
        require(index < len(SLOTS), "bad commit id")
        p.verify(0x1600, observed[list(SLOTS.values())[index]], True)
    if selector in (0x50, 0x52):
        require(observed[:OVERLAY.start] == original[:OVERLAY.start] and
                observed[OVERLAY.stop:] == original[OVERLAY.stop:],
                "unexpected overlay operation with active class changes")
        if selector == 0x52:
            p.verify(0x1600, observed[OVERLAY], True)
    if selector:
        p.state(selector)
        p.put(0x17f0, 0)
        for port in ports:
            port.state()
    # An aborted scratch write can leave all CODE at the verified original.
    # There is no patch to restore in that case.
    if observed == original:
        quiesce(ports)
        return
    restore(ports, original, observed)


def restore(ports, original, image, directory=None):
    check_image(ports, image, directory)
    quiesce(ports)
    p = ports[0]
    if image == original:
        return
    change(p, "MAIN", image, original)
    stock_partition(p)
    area = SLOTS["DISPATCH"]
    commit(p, "DISPATCH", image[area], SKIP_CLASS)
    change(p, "SETUP", image, original)
    for name in reversed(DATA):
        change(p, name, image, original)
    commit(p, "DISPATCH", SKIP_CLASS, original[area])
    p.overlay(image[OVERLAY], original[OVERLAY])
    p.stage(0x1790, bytes(96))
    check_image(ports, original)


def reenumerate(paths):
    for path in paths:
        cycle(path)
    time.sleep(1.5)  # let both host drivers finish their control requests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path, help="original V9b lab-code.bin or 8 KiB snapshot")
    parser.add_argument("action", choices=("snapshot", "probe", "status", "verify", "check",
                                          "install", "restore", "cycle", "switch", "recover"))
    parser.add_argument("--port", choices=PATHS, help="one end only, with the far end disconnected")
    parser.add_argument("--previous", type=Path, help="directory with the active IHX and map for switch")
    parser.add_argument("--build", type=Path, default=BUILD)
    opt = parser.parse_args()
    paths = (opt.port,) if opt.port else PATHS
    require(not opt.port or opt.action != "probe", "probe requires both ends")
    if opt.action in ("install", "restore", "cycle", "probe", "switch", "recover"):
        preflight(paths)
    ports = pair(paths)
    if opt.action == "snapshot":
        snapshot(ports, opt.original)
        return
    if opt.action == "status":
        status(ports)
        return
    original = reference(opt.original)
    if opt.action == "verify":
        check_image(ports, original)
        return
    image = build_image(original, opt.build)
    if opt.action == "check":
        check_image(ports, image, opt.build)
        return
    if opt.action == "probe":
        probe(ports, original, image)
        return
    if opt.action == "switch":
        require(opt.previous is not None, "switch needs --previous")
        old = build_image(original, opt.previous)
        switch(ports, original, old, image, opt.previous, opt.build)
    elif opt.action == "install":
        install(ports, original, image, opt.build)
    elif opt.action == "recover":
        recover(ports, original, image)
    elif opt.action == "restore":
        restore(ports, original, image, opt.build)
    elif opt.action == "cycle":
        check_image(ports, image, opt.build)
        if opt.port:
            ports[0].solo()
    import usb.util
    for port in ports:
        usb.util.dispose_resources(port.usb)
    reenumerate(paths)
    if opt.action in ("restore", "recover"):
        check_image(pair(paths), original)
    else:
        active = pair(paths)
        check_binding(active, image, opt.build)
        check_image(active, image, opt.build)


if __name__ == "__main__":
    with exclusive():
        main()
