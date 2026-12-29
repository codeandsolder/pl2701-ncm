"""Build the SDCC modules without startup or private PL2701 binaries."""
from collections import Counter
from pathlib import Path
import re
import subprocess as sp
import sys

from fixture import require
from image import ROOT, read_hex, regions, symbols

MODULES = {"ncm": "CONTROL", "descriptor": "GETDESC", "notification": "NOTIFY",
           "control": "EP0", "link": "LINK", "irq": "IRQ", "event": "EVENT", "loader": "LOADER",
           "boot": "PROVISION"}
FIXED = {"GATES": (0xf200, 0xf260), "REGIONS": (0xf260, 0xf2a0),
         "LOADSTUB": (0xf2a0, 0xf2a6), "LOADER": (0xf2a6, 0xf390)}


def assign(sizes):
    free = []
    for name, area in regions().items():
        if name in ("DISPATCH", "MAIN", "SETUP", "PADDING"):
            continue
        if free and free[-1][1] == area.start:
            free[-1][1] = area.stop
        else:
            free.append([area.start, area.stop])
    out = {}
    for key, (start, end) in FIXED.items():
        require(0 < sizes[key] <= end-start, f"V9b overlay overflow in {key}")
        out[key] = start
    # First try class-only segments. Unused overlay bytes are also available.
    free.extend([[start+sizes[k], end] for k, (start, end) in FIXED.items()])
    areas = sorted(set(MODULES.values()) - {"LOADER"} | {"DESCRIPTORS"},
                   key=lambda k: (-sizes[k], k))
    def fit(keys):
        if not keys:
            return True
        key = keys[0]
        for p in sorted(free, key=lambda x: (x[1]-x[0], x[0])):
            if p[1]-p[0] < sizes[key]:
                continue
            out[key] = p[0]
            p[0] += sizes[key]
            if fit(keys[1:]):
                return True
            p[0] -= sizes[key]
        return False

    require(fit(areas), f"no safe CODE layout fits {sizes}")
    return out


def main():
    cc, assembler, *flags = sys.argv[1:]
    lab = "--standalone" not in flags
    modules = MODULES.copy()
    if not lab:
        flags.remove("--standalone")
        flags.append("-DSTANDALONE")
        del modules["loader"]
    opts = [cc, "-mmcs51", "--model-large", "--opt-code-size", *flags]
    abi = (ROOT / "firmware/abi.asm").read_text()
    Path("gates.asm").write_text(f"LAB = {int(lab)}\n" + abi)
    sp.run([assembler, "-plosgff", "abi.rel", "gates.asm"], check=True)
    objects = ["abi.rel"]
    for file, area in modules.items():
        objects.append(area + ".rel")
        const = "REGIONS" if area == "LOADER" else "DESCRIPTORS"
        sp.run([*opts, "-DPL2701", "--codeseg", area, "--constseg", const,
                "-c", str(ROOT / "firmware" / (file+".c")), "-o", objects[-1]], check=True)
    sizes = Counter()
    for obj in objects:
        for name, size in re.findall(r"^A (\w+) size (\w+)", Path(obj).read_text(), re.M):
            if int(size, 16):
                sizes[name] += int(size, 16)
    areas = ["GATES", *modules.values(), "DESCRIPTORS"]
    if lab:
        areas.extend(["LOADSTUB", "REGIONS"])
    require(set(sizes) == {*areas, "REG_BANK_0", "XSEG"}, f"unsafe storage, inspect {sizes}")
    require(sizes["XSEG"] <= 0xe0, "collision with provisioning data")
    if lab:
        layout = assign(sizes)
    else:
        layout = {}
        addr = 0xe100
        for area in areas:
            layout[area] = addr
            addr += sizes[area]
        require(addr <= 0xfff4, "CODE overlaps provisioning data")
    linker = "-Wl" + ",".join(f"-b{k}={v:#x}" for k, v in layout.items())
    sp.run([*opts, "--nostdlib", "--xram-loc", "0x1700", linker,
            "-o", "active.ihx", *objects], check=True)
    names = symbols("active.map")
    code = read_hex("active.ihx")
    expected = set()
    for key, addr in sorted(layout.items(), key=lambda p: p[1]):
        expected.update(range(addr, addr+sizes[key]))
        print(f"{key:12s} {addr:04x}..{addr+sizes[key]-1:04x} {sizes[key]:4} bytes")
    require(expected == code.keys() and names["payload"] == 0x1700, "unexpected link layout")
    require(not any(a in code for a in range(0xe000, 0xe100)), "jump table overlap")
    if lab:
        expected_table = b"".join(p.start.to_bytes(2, "little") + bytes([p.stop-p.start])
                                  for p in regions().values())
        require(bytes(code[layout["REGIONS"]+i] for i in range(len(expected_table))) == expected_table,
                "region table differs from host")
        print(f"{len(code)} CODE bytes plus three jumps, {sizes['XSEG']} XDATA bytes")
    else:
        require("load_region" not in names, "lab loader linked in standalone mode")
        print(f"{len(code)} CODE bytes plus header, jumps, seed and trailer, {sizes['XSEG']} XDATA bytes")


if __name__ == "__main__":
    main()
