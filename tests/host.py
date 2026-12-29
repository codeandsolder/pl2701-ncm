"""Inject interruptions in the host-side loader without USB or captured ROM."""
from contextlib import redirect_stdout
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixture import exclusive
from image import build_image, intel_hex, read_hex, startup_image
from lab import BUILD, OVERLAY, Port
import live


class Cable(Port):
    """Model the two volatile copy commands and the shared selector."""

    def __init__(self, original):
        self.path = "test"
        self.code = bytearray(original)
        self.ram = bytearray(65536)
        self.ram[0xfd31] = 4
        self.ram[0xfc01] = 0x82
        for base in (0xfc40, 0xfe40, 0xfc80, 0xfe80):
            self.ram[base+7] = 0x20
        self.steps = []
        self.pending_short = False
        self.writes = 0

    def get(self, addr, size, value=6):
        if size in (8, 9):
            mem = self.code if size == 8 else self.ram
            return bytes(mem[addr:addr+8])
        assert size == 1
        self.writes += 1
        self.ram[addr] = value
        if addr == 0xfd30:
            self.ram[addr] = 0
        if addr == 0x17f0:
            if value == 0x51:
                self.code[OVERLAY] = self.ram[0x1600:0x1790]
                self.ram[addr] = 0x52
            if value == 0xc1:
                slot = list(live.SLOTS.values())[self.ram[0x17ef]]
                self.code[slot] = self.ram[0x1600:0x1600+slot.stop-slot.start]
                self.ram[addr] = 0xd1
            self.steps.append((bytes(self.code), bytes(self.ram)))
        if self.pending_short:
            self.pending_short = False
            return b""
        return bytes([self.ram[addr]])


class Loader(unittest.TestCase):
    def setUp(self):
        # Alternating synthetic bytes make any unintended overwrite observable.
        original = bytearray(range(256))*256
        original[0xe028:0xe02b] = bytes.fromhex("02 bf b5")
        original[0xfff4:0xfffc] = bytes(8)
        self.original = bytes(original)
        self.image = build_image(self.original, BUILD)
        self.port = Cable(self.original)
        self.ports = [self.port]
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(live, "detach"))
        self.enterContext(patch.object(live, "descriptors"))

    def install(self):
        live.install(self.ports, self.original, self.image, BUILD)
        self.assertEqual(self.port.code, self.image)

    def test_interrupted_install_restore(self):
        self.install()
        self.port.ram[0xfd31] = 0
        live.restore(self.ports, self.original, self.image)
        self.assertEqual(self.port.code, self.original)
        self.assertEqual(self.port.ram[0xfd31], 4)
        self.assertGreaterEqual(len(self.port.steps), 46)
        for i, (code, ram) in enumerate(tuple(self.port.steps)):
            with self.subTest(step=i):
                cable = Cable(code)
                cable.ram[:] = ram
                live.recover([cable], self.original, self.image)
                self.assertEqual(cable.code, self.original)
                cable.state()

    def test_guards(self):
        self.port.code[0xe101] ^= 1
        with self.assertRaises(RuntimeError):
            live.recover(self.ports, self.original, self.image)
        self.port.code[0xe101] ^= 1
        self.port.ram[0xfe01] = 0x82
        with self.assertRaises(RuntimeError):
            self.install()
        self.port.ram[0xfe01] = 0x80
        for selector, latch in ((0x51, 0), (0xd1, 0), (0x52, 0), (0, 1), (0xc1, 0), (0xd3, 0)):
            self.port.ram[0x17f0] = selector
            self.port.ram[0x17f2] = latch
            with self.assertRaises(RuntimeError):
                live.recover(self.ports, self.original, self.image)
        self.assertEqual(self.port.writes, 0)

    def test_short_ep0_reply(self):
        self.port.pending_short = True
        self.port.put(0x1601, 37)
        self.assertEqual(self.port.writes, 1)
        self.port.pending_short = True
        with self.assertRaises(RuntimeError):
            self.port.put(0x17f0, 0x50)
        self.assertEqual(self.port.writes, 2)

    def test_snapshot(self):
        digest = hashlib.sha256(self.original[0xe000:]).hexdigest()
        with tempfile.TemporaryDirectory() as work, patch.object(live, "PATCH_SHA256", digest):
            out = Path(work) / "patch"
            live.snapshot(self.ports, out)
            self.assertEqual(out.read_bytes(), self.original[0xe000:])
            with self.assertRaises(FileExistsError):
                live.snapshot(self.ports, out)

    def test_startup(self):
        seed = b"abcdef"
        boot = startup_image(self.original, BUILD, seed)
        self.assertEqual(boot[0xfff4:0xfffa], seed)
        self.assertEqual(boot[0xe02b:0xfff4], self.image[0xe02b:0xfff4])
        self.assertEqual(boot[:0xe028], self.image[:0xe028])
        self.assertEqual(boot[0xfffa:], self.image[0xfffa:])

    def test_hex(self):
        with tempfile.TemporaryDirectory() as work:
            out = Path(work) / "active.ihx"
            encoded = intel_hex(self.image)
            out.write_text(encoded)
            self.assertEqual(bytes(read_hex(out).values()), self.image)
            for bad in (encoded[:-13], encoded + encoded, encoded[:9]+"ff"+encoded[11:]):
                out.write_text(bad)
                with self.assertRaises(RuntimeError):
                    read_hex(out)

    def test_lock(self):
        with exclusive(), self.assertRaises(RuntimeError), exclusive():
            self.fail("double lock")


if __name__ == "__main__":
    unittest.main()
