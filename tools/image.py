"""Read the sparse SDCC output and the allowed CODE regions."""
from pathlib import Path
import re

from fixture import require

ROOT = Path(__file__).resolve().parents[1]


def regions():
    data = (ROOT / "firmware/regions.def").read_text()
    entries = {}
    seen = set()
    for name, lo, hi in re.findall(r"^REGION\((\w+),\s*(0x\w+),\s*(0x\w+)\)", data, re.M):
        lo, hi = int(lo, 16), int(hi, 16)
        require(name not in entries and 0 < hi-lo <= 255 and 0xe010 <= lo < hi <= 0xfffc,
                f"bad region {name}")
        require(not seen.intersection(range(lo, hi)), f"overlap at {name}")
        seen.update(range(lo, hi))
        entries[name] = slice(lo, hi)
    require(len(entries) == data.count("REGION("), "unparsed region")
    return entries


def read_hex(path):
    result = {}
    eof = False
    for line in Path(path).read_text().splitlines():
        require(line.startswith(":") and not eof, "malformed IHX")
        record = bytes.fromhex(line[1:])
        require(len(record) == record[0]+5 and sum(record) % 256 == 0, "bad IHX checksum")
        addr = int.from_bytes(record[1:3], "big")
        if record[3] == 1 and record[0] == 0:
            eof = True
            continue
        require(record[3] == 0 and addr+record[0] <= 65536, "unsupported record")
        for i, b in enumerate(record[4:-1], addr):
            require(i not in result, f"overlapping code {i:04x}")
            result[i] = b
    require(eof and result, "incomplete IHX")
    return result


def intel_hex(data):
    """Encode a contiguous program image for a local uCsim session."""
    require(0 < len(data) <= 65536, "unexpected size")
    lines = []
    for i in range(0, len(data), 32):
        block = data[i:i+32]
        record = bytes([len(block), i >> 8, i & 255, 0]) + block
        lines.append(":" + record.hex() + f"{(-sum(record)) & 255:02x}")
    return "\n".join(lines) + "\n:00000001ff\n"


def symbols(path):
    return {name: int(addr, 16) for addr, name in re.findall(
        r"^[CD]:\s+([\da-fA-F]+)\s+_(\w+)\s", Path(path).read_text(), re.M)}


def ljmp(dest):
    return b"\x02" + dest.to_bytes(2, "big")


def mac(seed, port):
    require(len(seed) == 6 and port in (0, 1), "bad MAC seed or port")
    address = bytearray(seed)
    address[0] = (address[0] & 0xfc) | 2
    address[5] = (address[5] & 0xfe) | port
    return address.hex().upper()


def region_table():
    return b"".join(p.start.to_bytes(2, "little") + bytes([p.stop-p.start])
                    for p in regions().values())


def checked_layout(directory, data):
    """Recheck the linked memory layout, including older builds.

    An IHX checksum covers one record. It cannot catch dropped records, a
    valid map from another build or a different firmware region table.
    """
    path = directory / "active.map"
    names = symbols(path)
    segments = re.findall(r"^(\w+)\s+([\da-fA-F]+)\s+([\da-fA-F]+) = .*\(REL,CON,(CODE|XDATA)\)",
                          path.read_text(), re.M)
    expected = set()
    xdata = []
    table = None
    for name, addr, size, kind in segments:
        start, length = int(addr, 16), int(size, 16)
        if kind == "XDATA":
            xdata.append((start, length))
            continue
        if name == "REGIONS":
            require(0xf250 <= start and start+length <= 0xf2a0 and length == len(region_table()),
                    "wrong region table location")
            table = start
        require(start + length <= 65536, f"invalid {name} address")
        span = range(start, start+length)
        require(not expected.intersection(span), f"overlap at {name}")
        expected.update(span)
    require(data.keys() == expected, "IHX coverage differs from map")
    require(len(xdata) == 1 and xdata[0][0] == names.get("payload") == 0x1700
            and 112 <= xdata[0][1] <= 0xe0, "wrong XDATA layout")
    return names, table


def lab_layout(directory, data):
    """Check V9b entry points and the copy commands before writing to RAM."""
    names, table = checked_layout(directory, data)

    def check(addr, block, what):
        require(all(data.get(addr+i) == b for i, b in enumerate(block)), f"bad {what}")

    def target(key):
        addr = names.get(key)
        require(addr in data, f"missing {key}")
        return addr.to_bytes(2, "big")

    check(0xf200, ljmp(0x7efd), "resident EP0 bypass")
    check(0xf203, bytes.fromhex("90 01 00 e0 b4 c0 08 a3 e0 b4 f7 03 02 ff 28"), "lab channel")
    check(0xf218, b"\x12" + target("handle_setup"), "setup call")
    check(0xf245, b"\x8f\x82\x02" + target("bus_event"), "event hook")
    check(0xf24a, b"\x12" + target("poll_link") + ljmp(0x42f0), "poll hook")
    require(table is not None, "missing loader region table")
    check(table, region_table(), "loader region table")
    check(0xf2a0, b"\x12" + target("load_region") + ljmp(0xf3b9), "loader call")
    check(names.get("ncm_config", 0), bytes([9, 2, 112, 0, 2, 1]), "configuration pointer")
    require([names.get(k + "_entry") for k in ("setup", "event", "poll")] ==
            [0xf203, 0xf245, 0xf24a], "wrong ROM entry points")
    return names


def build_image(original, directory):
    from lab import OVERLAY
    require(len(original) == 65536, "bad reference length")
    image = bytearray(original)
    image[OVERLAY] = bytes(400)
    allowed = set(range(OVERLAY.start, OVERLAY.stop))
    slots = regions()
    for name, part in slots.items():
        if name not in ("DISPATCH", "SETUP", "MAIN", "PADDING"):
            allowed.update(range(part.start, part.stop))
    data = read_hex(directory / "active.ihx")
    require(data.keys() <= allowed, "code outside live regions")
    for addr, b in data.items():
        image[addr] = b
    names = lab_layout(directory, data)
    for region, entry in (("MAIN", "poll"), ("SETUP", "setup"), ("DISPATCH", "event")):
        image[slots[region]] = ljmp(names[entry + "_entry"])
    return bytes(image)


def startup_image(original, directory, seed):
    """Emulator input only. Give the ROM's optional vendor-class init slot
    to the MAC provisioning callback, keeping hardware init and V9b intact."""
    image = bytearray(build_image(original, directory))
    require(len(seed) == 6 and image[0xfff4:0xfffc] == bytes(8), "missing seed slot")
    require(image[0xe028:0xe02b] == ljmp(0xbfb5), "unexpected vendor init")
    image[0xfff4:0xfffa] = seed
    image[0xe028:0xe02b] = ljmp(symbols(directory / "active.map")["provision"])
    return bytes(image)
