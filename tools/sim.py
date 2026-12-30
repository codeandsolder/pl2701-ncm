"""Run linked MCS-51 entry points in uCsim. USB/DMA are memory models only."""
from pathlib import Path
import re
import subprocess as sp
import sys

from fixture import require
from image import regions, symbols, read_hex
from standalone import standalone_patch


class Sim:
    def __init__(self, directory=Path("."), standalone=False):
        self.log = []
        self.expected = []
        self.names = symbols(directory / "active.map")
        self.standalone = standalone
        self.runs = 0

    def write(self, space, start, data):
        data = bytes(data)
        for pos in range(0, len(data), 16):
            values = " ".join(f"{n:#x}" for n in data[pos:pos+16])
            self.log.append(f"set memory {space} {start+pos:#x} {values}")

    def check(self, space, start, data):
        for i, b in enumerate(data):
            expr = f"{space}[{start+i:#x}]"
            self.log.append("expression /X " + expr)
            self.expected.append((self.runs, expr, b))

    def run(self, start, stop):
        self.runs += 1
        self.log.append(f"run {start:#x} {stop:#x}")
        self.check("sfr", 0x81, [0xd4])

    def setup(self, port, pkt, response):
        self.write("iram", 1, [0xa1, 0, 0xfe, 2*port, 0])
        self.write("xram", 0x0100, bytes.fromhex(pkt))
        fallback = 0x0056 if self.standalone else 0xff28
        self.run(self.names["setup_entry"], {254: fallback, 255: 0x67e7}.get(response, 0x7efd))
        if response == 254:
            self.check("iram", 1, [0xa1, 0, 0xfe, 2*port, 0])
        elif response == 255:
            self.check("iram", 6, [2*port, 0])
        else:
            self.check("iram", 3, [port, 0, response, 0x17, 0])

    def usb2(self, usb3_config):
        # Form a separate expected byte string by retaining only the
        # interface descriptors and the three non-companion endpoints.
        config = bytearray(usb3_config[:62] + usb3_config[68:93] + usb3_config[99:106])
        config[2] = 94
        config[8] = 48
        config[44:46] = (1514).to_bytes(2, "little")
        require(len(config) == 94 and config[-7:-4] == b"\x07\x05\x89", "invalid HS configuration")
        for port, reg in enumerate((0xfc01, 0xfe01)):
            self.write("xram", reg, [0x81])
            self.setup(port, "80 06 00 01 00 00 12 00", 18)
            self.check("xram", 0x1700, bytes.fromhex("12 01 00 02 ef 02 01 40 11 07 00 75 00 01 00 02 03 01"))
            self.setup(port, "80 06 00 06 00 00 0a 00", 10)
            self.check("xram", 0x1700, bytes.fromhex("0a 06 00 02 ef 02 01 40 01 00"))
            for kind, size in ((2, 512), (7, 64)):
                config[1] = kind
                config[-10:-8] = config[-3:-1] = size.to_bytes(2, "little")
                self.write("xram", reg+0x36, [0x80])
                self.setup(port, f"80 06 00 {kind:02x} 00 00 40 00", 64)
                self.check("xram", 0x1700, config[:64])
                self.setup(port, f"80 06 00 {kind:02x} 00 00 ff 00", 255)
                self.write("xram", reg+0x36, [0x20])
                self.setup(port, f"80 06 00 {kind:02x} 00 00 ff 00", 30)
                self.check("xram", 0xf000+0x200*port, config[:64])
                self.check("xram", 0x1700, config[64:])
            self.setup(port, "01 0b 01 00 01 00 00 00", 0)
            self.run(self.names["poll_entry"], 0x42f0)
            self.check("xram", 0x17ea, [port])
        for src in (0x1000, 0x1400):
            self.check("xram", src, bytes.fromhex("a1 2a 00 00 00 00 08 00 00 c2 eb 0b 00 c2 eb 0b"))
        self.run(self.names["poll_entry"], 0x42f0)
        self.write("xram", 0xfe01, [0x82])
        self.run(self.names["poll_entry"], 0x42f0)
        self.check("xram", 0x17ea, [0])
        self.check("xram", 0x1000, bytes.fromhex("a1 00 00 00 00 00 00 00"))

    def exercise(self):
        self.write("sfr", 0x81, [0xd4])
        self.write("iram", 0x1f, [0xa1])
        self.log.append("fill xram 0x1700 0x17ff 0")
        self.log.append("fill xram 0xfc00 0xfeff 0")
        self.write("xram", 0x17e0, [0x11, 0x22, 0x33, 0x44, 0x55, 0x66])
        for bank in (0xfc01, 0xfe01):
            self.write("xram", bank, [0x82])
        code = read_hex("active.ihx")
        cfg = self.names["ncm_config"]
        params = self.names["params"]
        size = [code[params+4], code[params+5], 0, 0]
        self.write("xram", 0x168, bytes(4))
        self.write("xram", 0x267, bytes(4))
        for p in (0, 1):
            if self.standalone:
                self.setup(p, "80 06 00 01 00 00 12 00", 18)
                self.check("xram", 0x1700, bytes.fromhex("12 01 00 03 ef 02 01 09 11 07 00 75 00 01 00 02 03 01"))
                self.setup(p, "80 06 02 03 09 04 ff 00", 22)
                self.check("xram", 0x1700, bytes([22, 3]) + "PL2701 NCM".encode("utf-16le"))
                self.setup(p, "c0 f7 06 7b 00 e0 08 00", 255)
                self.setup(p, "c0 f6 00 00 00 00 40 00", 255)
            else:
                self.setup(p, "80 06 00 01 00 00 12 00", 254)
                self.setup(p, "c0 f7 06 7b 00 e0 08 00", 254)
                self.setup(p, "c0 f6 00 00 48 00 40 00", 64)
                self.check("xram", 0x1700, [code[0xf200+i] for i in range(64)])
                self.setup(p, "c0 f6 00 00 80 00 40 00", 255)
            for n in (0, 9, 64, 65, 112, 255, 256):
                length = n.to_bytes(2, "little").hex()
                count = min(n, 112)
                self.write("xram", 0xf000+0x200*p+count, [0x55])
                self.setup(p, f"80 06 00 02 00 00 {length}", 0)
                self.check("xram", 0xf000+0x200*p, [code[cfg+i] for i in range(count)]+[0x55])
            self.setup(p, "80 06 04 03 09 04 ff 00", 26)
            self.check("xram", 0x1700, bytes([26, 3])+f"12223344556{6+p}".encode("utf-16le"))
            self.setup(p, "00 09 01 00 00 00 00 00", 254)
            self.setup(p, "a1 80 00 00 00 00 1c 00", 28)
            self.check("xram", 0x1700, [28, 0, 1, 0, *size])
            self.setup(p, "21 84 00 00 00 00 00 00", 0)
            self.setup(p, "21 84 01 00 00 00 00 00", 255)
            self.setup(p, "21 86 00 00 00 00 04 00", 255)
            self.write("xram", [0x168, 0x267][p], size)
            self.setup(p, "21 86 00 00 00 00 04 00", 0)
            self.setup(p, "01 0b 00 00 01 00 00 00", 0)
            self.setup(p, "01 0b 01 00 01 00 00 00", 0)
            self.setup(p, "81 0a 00 00 01 00 01 00", 1)
            self.check("xram", 0x1700, [1])
            self.setup(p, "81 06 00 22 04 00 ff 00", 255)
        for i, pkt in enumerate(["a1 2a 00 00 00 00 08 00 00 f9 02 95 00 f9 02 95",
                                 "a1 00 01 00 00 00 00 00"]):
            self.run(self.names["poll_entry"], 0x42f0)
            self.check("xram", 0xfd51, [len(bytes.fromhex(pkt))])
            for src in (0x1000, 0x1400):
                self.check("xram", src, bytes.fromhex(pkt))
            self.check("xram", 0x17e8, [i+1, i+1, 1])
        for p in (0, 1):
            self.write("xram", 0xfd30, [0])
            self.setup(p, "01 0b 00 00 01 00 00 00", 0)
            self.setup(p, "01 0b 01 00 01 00 00 00", 0)
            for i, size in enumerate((16, 8, 8)):
                self.run(self.names["poll_entry"], 0x42f0)
                self.check("xram", 0xfd30, [10])
                self.check("xram", 0xfd51, [size])
                count = 3 + 2*p + min(i, 1)
                self.check("xram", 0x17e8, [count, count, 1])
        self.write("iram", 7, [9])
        dest = self.names["event_entry"]
        self.write("rom", 0x500, [0x12, dest >> 8, dest & 255])
        self.run(0x500, 0x503)
        self.run(self.names["poll_entry"], 0x42f0)
        self.check("xram", 0x1000, bytes.fromhex("a1 00 00 00 00 00 00 00"))
        self.check("xram", 0x17ea, [0])
        if self.standalone:
            self.usb2(bytes(code[cfg+i] for i in range(112)))
            data = standalone_patch(Path("."), bytes(range(6)))
            require(len(data) == 8192 and data[-4:] == b"JUMP", "standalone header error")
            # Controller reset runs in interrupt bank 1. The C wrapper must
            # preserve R6:R7 until the mask ROM consumes the controller ID.
            dest = self.names["reset_controller"]
            self.write("rom", 0x500, [0x12, dest >> 8, dest & 255])
            self.write("rom", 0x45dc, [0x22])
            self.write("sfr", 0xd0, [8])
            for p in (0, 1):
                self.write("iram", 0x20, [0x8a, 0x8a])
                self.write("iram", 0xe, [p*2, 0])
                self.log.append("run 0x500 0x45dc")
                self.check("iram", 0xe, [p*2, 0])
                self.check("sfr", 0x81, [0xd8])
                self.write("iram", 0x20+p, [0])
                self.run(0x45dc, 0x503)
                self.check("iram", 0x20+p, [2])
                self.check("iram", 0x21-p, [0x8a])
            return
        for i, area in enumerate(regions().values()):
            count = area.stop - area.start
            data = bytes((0x91 + j*71 + i) % 256 for j in range(count))
            self.write("xram", 0x1600, data)
            self.write("xram", area.start - 1, bytes([0xab])*(count+2))
            self.write("xram", 0x17ef, [i, 0xc1])
            self.write("sfr", 0x87, [0x40])
            self.run(0xf2a0, 0xf3b9)
            self.check("sfr", 0x87, [0x40])
            self.check("xram", 0x17f0, [0xd1])
            self.check("xram", area.start-1, bytes([0xab])+data+bytes([0xab]))
        self.write("xram", 0x17ef, [len(regions()), 0xc1])
        self.run(0xf2a0, 0xf3b9)
        self.check("xram", 0x17f0, [0xd3])

    def execute(self, sim, firmware="active.ihx", label="adapter", timeout=15):
        self.log.append("state")
        Path(f"{label}.cmd").write_text("\n".join(self.log) + "\n")
        result = sp.run([sim, "-q", "-t", "52", "-c", "-", firmware],
                        input=f'exec "{label}.cmd"\nquit\n', capture_output=True,
                        text=True, timeout=timeout, check=True)
        Path(f"{label}.log").write_text(result.stdout + result.stderr)
        values = re.findall(r"^0x([0-9a-fA-F]+)\s*$", result.stdout, re.M)
        for (run, expr, want), got in zip(self.expected, values):
            require(want == int(got, 16), f"run {run} {expr} expected {want:#x} read 0x{got}")
        require(len(self.expected) == len(values), f"unexpected simulator output ({len(values)} checks)")
        high = re.search(r"Most value of stack pointer=\s+0x([0-9a-fA-F]+)", result.stdout)
        peak = f", peak SP {int(high[1], 16):#04x}" if high else ""
        print(f"{self.runs} {label} scenarios, {len(values)} register and byte checks passed{peak}")


if __name__ == "__main__":
    test = Sim(standalone="--standalone" in sys.argv[2:])
    test.exercise()
    test.execute(sys.argv[1])
