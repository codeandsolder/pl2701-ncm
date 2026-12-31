"""Optional local integration test with the owner's captured PL2701 CODE."""
from pathlib import Path
import os
import sys
import tempfile

from image import build_image, intel_hex, mac, startup_image
from lab import reference
from sim import Sim
from standalone import DEFAULT_TABLE, board_seed, read_board, standalone_patch
from fixture import require


def board_header():
    """Supply only configuration bytes read by the mask ROM, never patch code."""
    if os.environ.get("TEST_BOARD"):
        return read_board(os.environ["TEST_BOARD"])
    # Synthetic SPI signature, default controller settings, no PHY overrides.
    header = bytearray(512)
    header[:2] = b"\x7b\x06"
    header[0xfa], header[0xfd] = 12, 255
    header[0x100] = header[0x180] = 255
    return header


class RomSim(Sim):
    """Model the XDATA side of EP0 after the controller raises a setup event."""

    def __init__(self, mode, directory=None):
        self.boot = mode != "ram"
        self.high_speed = False
        standalone = mode == "standalone"
        super().__init__(directory or Path("standalone" if standalone else "."), standalone)

    def spi_load(self, image):
        """Run the original media probe and SPI read path with modeled register replies."""
        board = board_header()
        # No SD card. The simulator also wires P3.2 to EX0. Drive it low
        # only for the ROM's sampling instruction, then release the pin.
        self.log.append("run 0xbcc6 0x563e")
        self.write("sfr", 0xb0, [0xfb])
        self.log.append("run 0x563e 0x5641")
        self.write("sfr", 0xb0, [0xff])
        reads = [0, 8, 12, 13, 0xf9, 0xfa, 0xfc, 0xfd]
        for base in (0x100, 0x180):
            entries = board[base]
            require(entries == 255 or entries <= 63, "invalid board register count")
            reads.append(base)
            if entries != 255:
                reads.extend(range(base+1, base+1+2*entries))
        for address in reads:
            self.log.append("run 0x5641 0xa55e" if not address else "run 0xa565 0xa55e")
            n = 2 if not address else 1
            self.check("xram", 0xfd60, [4, 0xb0, 5, 0, n, 0])
            self.check("xram", 0xfd68, [3, 0, address >> 8, address & 255])
            self.write("xram", 0xfd6e, board[address:address+n][::-1])
            self.write("xram", 0xfd62, [2])
        self.log.append("run 0xa565 0xa04c")
        self.check("xram", 0x0d0f, [1])  # SPI
        self.check("xram", 0x0d86, [1])  # media present
        self.check("sfr", 0xa8, [0x17])
        # The ROM requested an 8192-byte read of offset 0200 into E000.
        self.check("xram", 0xfd60, bytes.fromhex("14 b0 09 00 00 20 00 e0 03 00 02 00 00 00"))
        self.write("rom", 0xe000, image[0xe000:])
        self.write("xram", 0xfd62, [0x0a])
        self.log.append("run 0xa04c 0xa82d")
        self.check("xram", 0xfd61, [0, 0])
        self.check("sfr", 0x81, [0xd6])

    def start(self, image):
        # Run reset, memory clear and the ROM's unpacking of initialized data.
        self.run(0, 0xb7dd)
        self.log.append("fill xram 0xfc00 0xffff 0")
        for base in (0xfc00, 0xfe00):
            self.write("xram", base+1, [0x82])
            self.write("xram", base+0xbd, [1])
        if self.boot:
            # b92b installs the ROM's default jump table with PCON.4 set.
            # s51 exposes those writes in XDATA. Mirror the table in CODE.
            self.log.append("run 0xb7dd 0xbcc6")
            self.check("sfr", 0x81, [0xd6])
            require(DEFAULT_TABLE == image[0x81e1:0x82d1], "different mask ROM gates")
            self.check("xram", 0xe010, DEFAULT_TABLE)
            self.check("xram", 0x040d, bytes.fromhex("06 7b 27 01"))
            self.log.append("fill rom 0xe000 0xffff 0")
            self.write("rom", 0xe010, DEFAULT_TABLE)
            self.spi_load(image)
            self.run(0xa82d, 0xb7e0)
            self.check("sfr", 0xa8, [0x97])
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

    def loop(self, reset_at_send=None):
        if reset_at_send is None:
            self.run(0xb7f8, 0xb7fe)
        else:
            self.log.append("run 0xb7f8 0x7efd")
            self.check("iram", 3, [reset_at_send, 0, 0, 0x17, 0])
            self.arm_interrupt(reset_at_send, 1)
            self.run(0x7efd, 0xb7fe)
        self.check("iram", 0x1f, [0, 0, 0])
        self.check("sfr", 0xa0, [0])

    def arm_interrupt(self, port, event):
        base = 0xfc00 + (port << 9)
        self.write("xram", base+0x12f, [0])
        self.write("xram", base+0xa, [event])
        self.log.append(f"set bit IE{port} 1")

    def interrupt(self, port, event):
        self.arm_interrupt(port, event)
        self.run(0xdf00, 0xdf08)

    def queue(self, requests, out=False):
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
                self.write("xram", base+0x37, [0 if out else 0x80])
                self.interrupt(port, 9)
                self.check("iram", 0x20+port, [flags[port]])
                self.check("xram", base+0x42, [0x1c if self.high_speed else 0x1e])
                self.check("xram", base+0x82, [0x14 if self.high_speed else 0x16])
        if not self.boot:
            self.write("iram", 0x20, flags)

    def submit(self, requests, out=False, reset_at_send=None):
        self.queue(requests, out)
        self.loop(reset_at_send)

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

    def overlapping_reads(self, image):
        """Deliver the next lab setup before the previous dispatch returns."""
        narrow = (0x4599, 0x459c, 0xe349, 0xf00a, 0x7efd, 0x1930, 0x7fe5)
        wide = (0x4599, 0x7efd, 0x1930, 0x7fe5)
        starts = ((bytes.fromhex("c0 f7 06 7b 28 ff 08 00"), image[0xff28:0xff30], narrow),
                  (bytes.fromhex("c0 f6 00 00 12 00 40 00"), image[0xe480:0xe4c0], wide))
        following = ((bytes.fromhex("c0 f7 06 7b 00 e0 08 00"), image[0xe000:0xe008]),
                     (bytes.fromhex("c0 f6 00 00 7f 00 40 00"), image[0xffc0:]))
        for port in (0, 1):
            for first, a, earlier in starts:
                for second, b in following:
                    for peer in (port, 1-port):
                        # The same port must wait for the command at 7FE7.
                        # The other controller can interrupt the first at any time.
                        before = earlier if peer != port else ()
                        for pc in (*before, 0x7fe8, 0x7fee, 0x4544):
                            self.queue({port: first})
                            self.log.append(f"run 0xb7f8 {pc:#x}")
                            if port == peer:
                                self.check_replies({port: a})
                            self.write("xram", 0xfc34 + (peer << 9), [0, 0, 0, 0x80])
                            self.write("xram", 0xf000 + (peer << 9), second)
                            self.arm_interrupt(peer, 9)
                            self.run(pc, 0xb7fe)
                            self.check_replies({peer: b} if port == peer else {port: a, peer: b})
                            self.check("iram", 0x1f, bytes(3))
                            self.check("xram", 0x17f0, bytes(3))

    def reopen(self):
        """Reactivate the data interface while ROM 42F0 is still dispatching."""
        for port in (0, 1):
            base = 0xfc00 + (port << 9)
            self.loop()
            self.write("xram", 0xfd30, [0])
            self.queue({port: bytes.fromhex("01 0b 00 00 01 00 00 00")})
            self.log.append("run 0xb7f8 0x4544")
            self.check_replies({port: b""})
            self.write("xram", base+0x34, [0])
            self.write("xram", base+0x37, [0x80])
            self.write("xram", 0xf000 + (port << 9), bytes.fromhex("01 0b 01 00 01 00 00 00"))
            self.arm_interrupt(port, 9)
            self.run(0x4544, 0xb7fe)
            self.check_replies({port: b""})
            self.check("xram", 0xfd30, [0])
            self.loop()
            self.check("xram", 0xfd30, [10, 0])
            self.check("xram", 0xfd51, [16])
            self.loop()
            self.check("xram", 0xfd51, [8])
            self.check("xram", 0x17ea, [1])

    def reset_config(self, image):
        """A SuperSpeed reset can clear the ROM speed flag before sending."""
        cfg = self.names["ncm_config"]
        full = bytes.fromhex("80 06 00 02 00 00 70 00")
        for port in (0, 1):
            self.submit({port: full}, reset_at_send=port)
            self.loop()
            self.check("xram", 0x17ea, [0])
            self.transfer(1-port, full.hex(), image[cfg:cfg+112])
            self.transfer(port, full.hex(), image[cfg:cfg+112])
            self.transfer(port, "81 0a 00 00 01 00 01 00", bytes([0]))
            self.submit({port: bytes.fromhex("00 09 01 00 00 00 00 00")})
            self.transfer(port, "01 0b 01 00 01 00 00 00")
            self.loop()
            self.check("xram", 0x17ea, [1])

    def aborted_config(self):
        """One HS host stops after the first packet. The peer must get its reply."""
        self.high_speed = True
        for port in (0, 1):
            self.write("xram", 0xfc01 + (port << 9), [0x81])
            self.interrupt(port, 1)
            self.loop()
            self.loop()
        short = bytes.fromhex("80 06 00 02 00 00 09 00")
        full = bytes.fromhex("80 06 00 02 00 00 ff 00")
        header = bytes.fromhex("09 02 5e 00 02 01 00 80 30")
        for port in (0, 1):
            self.transfer(port, short.hex(), header)
            self.submit({port: full, 1-port: short})
            self.check("xram", 0xf000 + (port << 9), header)
            self.check_replies({port: None, 1-port: header})
            self.transfer(port, short.hex(), header)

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
                              bytes([26, 3]) + mac(SEED, p).encode("utf-16le"))
                self.transfer(p, "c0 f7 06 7b 00 e0 08 00", None)
                self.transfer(p, "c0 f6 00 00 00 00 40 00", None)
            self.transfer(p, "80 06 00 02 00 00 09 00", image[cfg:cfg+9])
            self.transfer(p, "80 06 00 02 00 00 ff 00", image[cfg:cfg+112])
            self.transfer(p, "80 06 04 03 09 04 ff 00",
                          bytes([26, 3]) + mac(SEED, p).encode("utf-16le"))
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
        if not self.standalone:
            for i in range(0xe000, 0x10000, 248):
                a, b = i, 0xfff8-(i-0xe000)
                self.submit({p: bytes([0xc0, 0xf7, 6, 0x7b, n & 255, n >> 8, 8, 0])
                             for p, n in enumerate((a, b))})
                self.check_replies({0: image[a:a+8], 1: image[b:b+8]})
            for i in range(128):
                a, b = 0xe000 + 64*i, 0xffc0 - 64*i
                self.submit({p: bytes([0xc0, 0xf6, 0, 0, n, 0, 64, 0])
                             for p, n in enumerate((i, 127-i))})
                self.check_replies({0: image[a:a+64], 1: image[b:b+64]})
            self.transfer(0, "c0 f6 00 00 80 00 40 00", None)
            self.transfer(1, "c0 f6 00 00 7f 00 41 00", None)
        for p in (0, 1):
            self.write("xram", 0xfc01 + (p << 9), [0x80])
            self.loop()
            self.check("xram", 0x17ea, [0])
            self.write("xram", 0xfc01 + (p << 9), [0x82])
            self.transfer(p, "81 0a 00 00 01 00 01 00", bytes([0]))
            self.transfer(p, "01 0b 01 00 01 00 00 00")
            self.loop()
            self.check("xram", 0x17ea, [1])
        if self.boot:
            for p in (0, 1):
                # Reset while both speed registers still report SuperSpeed.
                self.interrupt(p, 1)
                self.check("iram", 0x20+p, [2])
                self.loop()
                self.loop()
                self.check("xram", 0x17ea, [0])
                self.transfer(p, "81 0a 00 00 01 00 01 00", bytes([0]))
                self.transfer(1-p, "81 0a 00 00 01 00 01 00", bytes([1]))
                self.submit({p: bytes.fromhex("00 09 01 00 00 00 00 00")})
                self.transfer(p, "01 0b 01 00 01 00 00 00")
                self.loop()
                self.check("xram", 0x17ea, [1])
            # A second reset can arrive before the first is dispatched.
            self.interrupt(1, 1)
            self.interrupt(0, 1)
            self.check("iram", 0x20, [2, 2])
            self.loop()
            self.loop()
            self.check("xram", 0x17ea, [0])
            for p in (0, 1):
                self.transfer(p, "81 0a 00 00 01 00 01 00", bytes([0]))
                self.submit({p: bytes.fromhex("00 09 01 00 00 00 00 00")})
                self.transfer(p, "01 0b 01 00 01 00 00 00")
            self.loop()
            self.check("xram", 0x17ea, [1])


SEED = board_seed(board_header()) if os.environ.get("TEST_BOARD") else bytes.fromhex("11 22 33 44 55 66")


def images(original, variants):
    for folder in (".", *variants):
        directory = Path(folder)
        yield directory, "ram", build_image(original, directory)
        yield directory, "startup", startup_image(original, directory, SEED)
    directory = Path("standalone")
    yield directory, "standalone", original[:0xe000] + standalone_patch(directory, SEED)


if __name__ == "__main__":
    sim, source, *variants = sys.argv[1:]
    original = reference(source, full=True)
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "merged.ihx"
        for directory, mode, merged in images(original, variants):
            if variants:
                print("Testing", directory, mode, flush=True)
            test = RomSim(mode, directory)
            test.exercise_rom(merged)
            if test.boot:
                test.reopen()
                test.reset_config(merged)
            if test.standalone:
                test.aborted_config()
            elif test.boot:
                test.overlapping_reads(merged)
            path.write_text(intel_hex(merged))
            test.execute(sim, str(path), mode)
