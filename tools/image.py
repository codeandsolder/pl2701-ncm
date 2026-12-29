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


def build_image(original, directory):
    from lab import OVERLAY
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
    names = symbols(directory / "active.map")
    for region, entry in (("MAIN", "poll"), ("SETUP", "setup"), ("DISPATCH", "event")):
        dest = names[entry + "_entry"]
        require(0xf203 <= dest < 0xf2a0, f"bad {entry} gate")
        image[slots[region]] = ljmp(dest)
    require(image[0xf200:0xf203] == ljmp(0x7efd), "missing resident EP0 bypass")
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
