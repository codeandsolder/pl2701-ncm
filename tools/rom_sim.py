"""Optional local integration test with the owner's captured PL2701 CODE."""
from pathlib import Path
import sys
import tempfile

from image import build_image, intel_hex, startup_image
from lab import reference
from sim import Sim
from standalone import DEFAULT_TABLE, standalone_patch
from fixture import require


class RomSim(Sim):
    """Model the XDATA side of EP0 after the controller raises a setup event."""

    def __init__(self, mode, directory=None):
        self.boot = mode != "ram"
        standalone = mode == "standalone"
        super().__init__(directory or Path("standalone" if standalone else "."), standalone)

    def start(self, image):
        # Run reset, memory clear and the ROM's unpacking of initialized data.
        self.run(0, 0xb7dd)
        self.log.append("fill xram 0xfc00 0xffff 0")
        for base in (0xfc00, 0xfe00):
            self.write("xram", base+1, [0x82])
            self.write("xram", base+0xbd, [1])
        if self.boot:
            # b92b installs the ROM's default jump table with PCON.4 set.
            # s51 exposes those writes in XDATA. Run the initial setup of
            # both controllers with the default gates. Skip external media
            # detection and SPI DMA. Model DMA by replacing the default table
            # in CODE, then resume at the ROM's header and trailer checks.
            self.log.append("run 0xb7dd 0xbcc6")
            self.check("sfr", 0x81, [0xd6])
            require(DEFAULT_TABLE == image[0x81e1:0x82d1], "different mask ROM gates")
            self.check("xram", 0xe010, DEFAULT_TABLE)
            self.check("xram", 0x040d, bytes.fromhex("06 7b 27 01"))
            self.write("rom", 0xe010, DEFAULT_TABLE)
            self.log.append("run 0x9399 0x939c")  # ROM timer 0 setup
            self.log.append("run 0x939f 0x93ad")
            self.check("sfr", 0x81, [0xd6])
            self.write("rom", 0xe010, image[0xe010:0xe100])
            self.write("sfr", 0xa8, [2])
            self.run(0xa82d, 0xb7e0)
            self.check("sfr", 0xa8, [0x82])
            self.write("xram", 0xfd3c, [0x10, 0x20])
            self.check("xram", 0x17e0, bytes(6))
            for entry in range(0xb7e0, 0xb7f8, 3):
                self.run(entry, entry+3)
                self.check("iram", 0x1f, [0])
            self.check("xram", 0x17e0, SEED)
            self.write("rom", 0xdf00, bytes(8))  # NOPs for pending interrupts
            self.write("sfr", 0xa8, [0x87])
            self.write("sfr", 0x88, [0x15])
            for base in (0xfc00, 0xfe00):
                for slot, ep in ((0x88, 1), (0x40, 8), (0x80, 9)):
                    self.check("xram", base+slot, [ep])
                self.write("xram", base+1, [0x82])
        else:
            self.write("iram", 0x49, [0])
            self.write("xram", 0x17e0, SEED)

    def loop(self):
        self.run(0xb7f8, 0xb7fe)
        self.check("iram", 0x1f, [0, 0, 0])
        self.check("sfr", 0xa0, [0])

    def submit(self, requests, out=False):
        flags = bytearray([0, 0, 0x80, 0x80])
        for port, packet in requests.items():
            base = 0xfc00 + (port << 9)
            flags[port] = 0x88 if out else 8
            if out:
                self.write("xram", base+0x36, [len(packet)])
            else:
                flags[port+2] |= 0x10
            self.write("xram", base+0x34, [0])
            self.write("xram", 0xf000 + (port << 9), packet)
            if self.boot:
                # Trigger EX0/EX1 in uCsim. Manually jumping to the vector
                # would let the same-priority timer interrupt use bank 1
                # underneath the ISR. Event 09 is EP0. Bit 7 means SETUP.
                self.write("xram", base+0x12f, [0])
                self.write("xram", base+0xa, [9])
                self.write("xram", base+0x37, [0 if out else 0x80])
                self.log.append(f"set bit IE{port} 1")
                self.run(0xdf00, 0xdf08)
                self.check("iram", 0x20+port, [flags[port]])
                self.check("xram", base+0x42, [0x1e])
                self.check("xram", base+0x82, [0x16])
        if not self.boot:
            self.write("iram", 0x20, flags)
        self.loop()

    def check_replies(self, replies):
        for port, response in replies.items():
            self.check("xram", 0xfc34 + (port << 9), [0x26 if response is None else 0x21])
            if response:
                self.check("xram", 0xf000 + (port << 9), response)

    def transfer(self, port, pkt, response=b"", data=None):
        self.submit({port: bytes.fromhex(pkt)})
        if data is not None:
            self.submit({port: data}, out=True)
        self.check_replies({port: response})

    def exercise_rom(self, image):
        self.start(image)
        cfg, params = self.names["ncm_config"], self.names["params"]
        size = image[params+4:params+8]
        for p in (0, 1):
            if self.standalone:
                self.submit({p: bytes.fromhex("00 31 28 00 00 00 00 00")})
                self.check("xram", 0xfc34 + (p << 9), [0x2c])
                self.transfer(p, "80 06 00 01 00 00 40 00", bytes.fromhex(
                    "12 01 00 03 ef 02 01 09 11 07 00 75 00 01 00 02 03 01"))
                self.transfer(p, "80 06 00 0f 00 00 16 00", bytes.fromhex(
                    "05 0f 16 00 02 07 10 02 02 00 00 00 0a 10 03 00 0e 00 01 0a ff 07"))
                self.transfer(p, "80 06 00 03 00 00 ff 00", bytes([4, 3, 9, 4]))
                self.transfer(p, "80 06 02 03 09 04 ff 00",
                              bytes([22, 3]) + "PL2701 NCM".encode("utf-16le"))
                self.transfer(p, "80 06 03 03 09 04 ff 00",
                              bytes([26, 3]) + f"12223344556{6+p}".encode("utf-16le"))
                self.transfer(p, "c0 f7 06 7b 00 e0 08 00", None)
            self.transfer(p, "80 06 00 02 00 00 09 00", image[cfg:cfg+9])
            self.transfer(p, "80 06 00 02 00 00 ff 00", image[cfg:cfg+112])
            self.transfer(p, "80 06 04 03 09 04 ff 00",
                          bytes([26, 3]) + f"12223344556{6+p}".encode("utf-16le"))
            self.submit({p: bytes.fromhex("00 09 01 00 00 00 00 00")})
            self.check("xram", 0xfc34 + (p << 9), [0x20])
            self.transfer(p, "a1 80 00 00 00 00 1c 00", image[params:params+28])
            self.transfer(p, "21 86 00 00 00 00 04 00", data=size)
            self.transfer(p, "21 86 00 00 00 00 04 00", None, bytes(4))
            self.transfer(p, "81 06 00 22 02 00 40 00", None)
            self.transfer(p, "21 84 00 00 00 00 00 00")
            self.transfer(p, "01 0b 01 00 01 00 00 00")
            self.transfer(p, "81 0a 00 00 01 00 01 00", bytes([1]))
        self.loop()
        self.check("xram", 0x17ea, [1])
        # Opposite requests are pending in the same main-loop iteration.
        # Each reply must have left the shared scratch before the other starts.
        for p in (0, 1):
            self.submit({p: bytes.fromhex("80 06 00 02 00 00 70 00"),
                         1-p: bytes.fromhex("a1 80 00 00 00 00 1c 00")})
            self.check_replies({p: image[cfg:cfg+112], 1-p: image[params:params+28]})
        for i in (() if self.standalone else range(0xe000, 0x10000, 248)):
            a, b = i, 0xfff8-(i-0xe000)
            self.submit({p: bytes([0xc0, 0xf7, 6, 0x7b, n & 255, n >> 8, 8, 0])
                         for p, n in enumerate((a, b))})
            self.check_replies({0: image[a:a+8], 1: image[b:b+8]})
        for p in (0, 1):
            self.write("xram", 0xfc01 + (p << 9), [0x80])
            self.loop()
            self.check("xram", 0x17ea, [0])
            self.write("xram", 0xfc01 + (p << 9), [0x82])
            self.transfer(p, "81 0a 00 00 01 00 01 00", bytes([0]))
            self.transfer(p, "01 0b 01 00 01 00 00 00")
            self.loop()
            self.check("xram", 0x17ea, [1])


SEED = bytes.fromhex("11 22 33 44 55 66")


if __name__ == "__main__":
    sim, source = sys.argv[1:]
    original = reference(source, full=True)
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "merged.ihx"
        for mode, merged in (("ram", build_image(original, Path("."))),
                             ("startup", startup_image(original, Path("."), SEED)),
                             ("standalone", original[:0xe000] + standalone_patch(Path("standalone"), SEED))):
            test = RomSim(mode)
            test.exercise_rom(merged)
            path.write_text(intel_hex(merged))
            test.execute(sim, str(path), mode)
