"""Inject interruptions in the host-side loader without USB or captured ROM."""
from contextlib import redirect_stdout, redirect_stderr
from errno import EPIPE
import hashlib
import io
import os
from pathlib import Path
import signal
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

from fixture import cached_pair, exclusive
from bench import full_blocks
from image import build_image, intel_hex, read_hex, startup_image, symbols
from lab import BUILD, OVERLAY, Port, pair
from standalone import board_seed, read_board, standalone_patch
import live
import ports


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
        self.pages = 0

    def control(self, request, value, index, size):
        assert (request, value, size) == (0xf6, 0, 64)
        self.pages += 1
        start = 0xe000+index*64
        return bytes(self.code[start:start+64])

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

    def test_control_spacing(self):
        # Use the real pair constructor, with two handles on one clock.
        class FakeTimeout(Exception):
            pass

        calls = []

        def transfer(kind, request, value, index, size, timeout):
            calls.append((now[0], (kind, request, value, index, size, timeout)))
            now[0] += .0002
            if index == 0xe000:
                raise FakeTimeout
            return bytes(size)

        def sleep(delay):
            now[0] += delay

        core = SimpleNamespace(USBTimeoutError=FakeTimeout,
                               find=lambda **kw: SimpleNamespace(ctrl_transfer=transfer))
        now = [0.]
        with (
            patch.dict(sys.modules, {"usb": SimpleNamespace(core=core), "usb.core": core}),
            patch("lab.device"), patch("lab.read", return_value="1"),
            patch.object(Port, "read", side_effect=[bytes.fromhex(v) for v in
                         ("02f390", "c0e0c0d0c082c083", "53a87fc0f0c000c0")]*2),
            patch("lab.time.monotonic", side_effect=lambda: now[0]),
            patch("lab.time.sleep", side_effect=sleep),
        ):
            left, right = pair()
            left.get(0xe100, 8)
            right.get(0xe200, 8)
            with self.assertRaises(TimeoutError):
                left.get(0xe000, 8)
            right.get(0x1600, 9)
            left.get(0xe300, 8)
            right.page(127)
            left.descriptor(0x0200, 0, 112)
            right.descriptor(0x0304, 0x0409, 255)
        self.assertEqual([round(s*1e6) for s, _ in calls], [0, 1200, 2400, 3600, 4300, 5500, 6200, 6900])
        self.assertEqual(calls[-2][1], (0x80, 6, 0x0200, 0, 112, 1000))
        self.assertEqual(calls[-1][1], (0x80, 6, 0x0304, 0x0409, 255, 1000))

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

    def test_stalled_scratch_write(self):
        stall = OSError(EPIPE, "stalled control transfer")
        address = 0x1714
        for landed in (False, True):
            with self.subTest(landed=landed):
                reply = bytes([37 if landed else 0]) + bytes(7)
                with patch.object(self.port, "get", side_effect=[stall, reply, b"\x25"]) as get:
                    self.port.put(address, 37)
                self.assertEqual(get.call_args_list, [call(address, 1, 37), call(address, 9)] +
                                 ([] if landed else [call(address, 1, 37)]))
        with patch.object(self.port, "get", side_effect=stall) as get:
            with self.assertRaises(OSError):
                self.port.put(0x17f0, 0x51)
            get.assert_called_once_with(0x17f0, 1, 0x51)

    def test_repair_staged_byte(self):
        address = 0x1600
        data = bytes([0x90, 0xf5, 0x82])
        stale = bytes([0x90, 0x82, 0x82])
        with patch.object(self.port, "xdata", side_effect=[stale, stale]):
            self.port.stage(address, data)
        self.assertEqual(self.port.writes, len(data) + 1)
        self.assertEqual(self.port.ram[address:address+len(data)], data)

    def test_scratch_reuse_checks_all_bytes(self):
        data = bytes(range(187))
        stale = bytes([255]) + data[1:]
        # A stale first read could cause the loader to skip a necessary
        # write. Check the entire region before triggering the copy.
        self.port.ram[0x1600:0x1600+len(data)] = stale
        with patch.object(self.port, "xdata", side_effect=[data, stale, stale]):
            self.port.stage(0x1600, data, reuse=True)
        self.assertEqual(self.port.writes, 1)
        self.assertEqual(self.port.ram[0x1600:0x1600+len(data)], data)
        self.port.ram[0x1600] = 255
        with patch.object(self.port, "xdata", side_effect=[data, stale, data]):
            with self.assertRaisesRegex(RuntimeError, "XDATA 1600"):
                self.port.stage(0x1600, data, reuse=True)
        self.assertFalse(self.port.steps)

    def test_snapshot(self):
        digest = hashlib.sha256(self.original[0xe000:]).hexdigest()
        with tempfile.TemporaryDirectory() as work, patch.object(live, "PATCH_SHA256", digest):
            out = Path(work) / "patch"
            peer = Cable(self.original)
            with (
                patch.object(self.port, "read", wraps=self.port.read) as first,
                patch.object(peer, "read", wraps=peer.read) as second,
            ):
                live.snapshot([self.port, peer], out)
                for reader in (first, second):
                    self.assertEqual(sum(c.args[:2] == (0xe000, 8192) for c in reader.call_args_list), 1)
            self.assertEqual(out.read_bytes(), self.original[0xe000:])
            with patch.object(self.port, "read", side_effect=AssertionError), self.assertRaises(FileExistsError):
                live.snapshot(self.ports, out)
            peer.code[0xe168] ^= 1
            with redirect_stderr(io.StringIO()), self.assertRaisesRegex(RuntimeError, "e168"):
                live.snapshot([self.port, peer], Path(work) / "bad")
            self.assertFalse((Path(work) / "bad").exists())

    def test_inconsistent_code_reports_first_bad_address(self):
        expected = bytes(32)
        changed = bytearray(expected)
        changed[13:15] = b"xy"
        out = io.StringIO()
        with redirect_stderr(out), patch.object(self.port, "read", side_effect=[changed, expected, expected]) as read:
            self.port.verify(0xee80, expected)
        self.assertIn("ee8d (2 of 32 bytes)", out.getvalue())
        self.assertEqual(read.call_count, 3)
        with redirect_stderr(io.StringIO()), patch.object(self.port, "read", side_effect=[changed, expected, changed]):
            with self.assertRaisesRegex(RuntimeError, "ee8d"):
                self.port.verify(0xee80, expected)
        self.assertEqual(self.port.writes, 0)

    def test_cycle_uses_verified_pages_before_and_after(self):
        pair = [Cable(self.image), Cable(self.image)]
        for port in pair:
            port.usb = object()
        util = SimpleNamespace(dispose_resources=lambda usb: None)
        with (
            patch.object(sys, "argv", ["live.py", "test.bin", "cycle"]),
            patch.dict(sys.modules, {"usb": SimpleNamespace(util=util), "usb.util": util}),
            patch.object(live, "reference", return_value=self.original),
            patch.object(live, "preflight"), patch.object(live, "pair", return_value=pair),
            patch.object(live, "check_binding"), patch.object(live, "reenumerate") as cycle,
        ):
            live.main()
            cycle.assert_called_once_with(live.PATHS)
            for port in pair:
                self.assertEqual(port.pages, 256)
                self.assertEqual(port.writes, 0)
            pair[0].code[0xe067] ^= 1
            with redirect_stderr(io.StringIO()), self.assertRaises(RuntimeError):
                live.main()
            cycle.assert_called_once_with(live.PATHS)
            self.assertEqual(pair[0].pages, 256)

    def test_paged_readback(self):
        self.enterContext(redirect_stderr(io.StringIO()))
        self.install()
        self.assertEqual(self.port.pages, 128)
        self.port.code[0xe067] ^= 1
        with self.assertRaises(RuntimeError):
            live.check_image(self.ports, self.image, BUILD)
        self.assertEqual(self.port.pages, 128)
        self.port.code[0xe067] ^= 1
        self.port.code[0xffff] ^= 1
        with self.assertRaisesRegex(RuntimeError, "ffff"):
            live.check_image(self.ports, self.image, BUILD)
        self.assertEqual(self.port.pages, 384)
        with self.assertRaises(RuntimeError):
            self.port.page(128)
        with patch.object(self.port, "control", side_effect=[b"", bytes(64)]):
            self.assertEqual(self.port.page(0), bytes(64))
        with patch.object(self.port, "control", return_value=bytes(63)):
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                self.port.page(0)

    def test_driver_binding(self):
        with tempfile.TemporaryDirectory() as work:
            usb = Path(work) / "devices"
            dev = usb / self.port.path
            dev.mkdir(parents=True)
            control = usb / (self.port.path + ":1.0")
            (control / "net/usb0").mkdir(parents=True)
            data = usb / (self.port.path + ":1.1")
            data.mkdir()
            start = symbols(BUILD / "active.map")["ncm_config"]
            cfg = self.image[start:start+112]
            descriptor = dev / "descriptors"
            descriptor.write_bytes(bytes(18) + cfg)
            with patch.object(live, "USB", usb), patch.object(live, "device", return_value=dev):
                with self.assertRaisesRegex(RuntimeError, "cdc_ncm"):
                    live.check_binding(self.ports, self.image, BUILD)
                bind = usb.parent / "drivers/cdc_ncm/bind"
                bind.parent.mkdir(parents=True)
                bind.touch()
                (data / "driver").symlink_to(usb / "other")
                with self.assertRaisesRegex(RuntimeError, "cdc_ncm"):
                    live.check_binding(self.ports, self.image, BUILD)
                self.assertEqual(bind.read_text(), "")
                (data / "driver").unlink()
                with self.assertRaisesRegex(RuntimeError, "cdc_ncm"):
                    live.check_binding(self.ports, self.image, BUILD)
                self.assertEqual(bind.read_text(), control.name)
                bind.write_text("")
                (control / "driver").symlink_to(bind.parent)
                live.check_binding(self.ports, self.image, BUILD)
                (control / "driver").unlink()
                descriptor.write_bytes(bytes(18) + cfg[:-1])
                with self.assertRaisesRegex(RuntimeError, "stale"):
                    live.check_binding(self.ports, self.image, BUILD)
                descriptor.write_bytes(bytes(18) + cfg)
                (usb / (self.port.path + ":1.2")).mkdir()
                with self.assertRaisesRegex(RuntimeError, "interfaces"):
                    live.check_binding(self.ports, self.image, BUILD)
                self.assertEqual(bind.read_text(), "")

    def test_parameter_switch(self):
        self.install()
        addr = symbols(BUILD / "active.map")["params"]
        second = bytearray(self.image)
        second[addr+4:addr+6] = second[addr+16:addr+18] = bytes([0, 240])
        second[addr+26] = 40
        self.assertIn(live.parameter_region(self.image, second, BUILD, BUILD), live.DATA)
        count = len(self.port.steps)
        live.switch(self.ports, self.original, self.image, second, BUILD, BUILD)
        self.assertEqual(self.port.code, second)
        self.assertEqual(len(self.port.steps), count+2)
        for code, ram in self.port.steps[count:]:
            cable = Cable(code)
            cable.ram[:] = ram
            live.recover([cable], self.original, second)
            self.assertEqual(cable.code, self.original)
        # Two NTB size bytes and the frame cap change. All remaining
        # scratch bytes still hold the previous parameter region.
        before = self.port.writes
        live.switch(self.ports, self.original, second, self.image, BUILD, BUILD)
        self.assertEqual(self.port.writes-before, 3+3)  # data, index, trigger and clear
        self.assertEqual(self.port.code, self.image)
        for offset in (0xe067, addr-1, addr+6, addr+16, addr+27, addr+28, 0xfffc):
            with self.subTest(offset=offset):
                second[offset] ^= 1
                self.assertIsNone(live.parameter_region(self.image, second, BUILD, BUILD))
                second[offset] ^= 1

    def test_mac_identity(self):
        with patch.object(live, "SERIAL_HASH", "ff22334455fe" + "00"*26):
            live.valid_macs(["FE22334455FF", "FE22334455FE"])
            live.valid_macs(["FE22334455FE"])
            with self.assertRaises(RuntimeError):
                live.valid_macs(["FE22334455FF", "FE22334455FF"])
            with self.assertRaises(RuntimeError):
                live.valid_macs(["FF22334455FF"])

    def test_startup(self):
        seed = b"abcdef"
        boot = startup_image(self.original, BUILD, seed)
        self.assertEqual(boot[0xfff4:0xfffa], seed)
        self.assertEqual(boot[0xe02b:0xfff4], self.image[0xe02b:0xfff4])
        self.assertEqual(boot[:0xe028], self.image[:0xe028])
        self.assertEqual(boot[0xfffa:], self.image[0xfffa:])

    def test_per_unit_patch(self):
        serial = "1234567890ABCDEF"
        header = bytearray(512)
        header[:6] = bytes.fromhex("7b 06 11 07 00 75")
        header[0x6c:0x8e] = b"\x22\x03" + serial.encode("utf-16le")
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "backup"
            path.write_bytes(header + bytes(8192))
            self.assertEqual(read_board(path), header)
            path.write_bytes(header[:-1])
            with self.assertRaisesRegex(RuntimeError, "board header"):
                read_board(path)
        seed = board_seed(header)
        self.assertEqual(seed, hashlib.sha256(serial.encode()).digest()[:6])
        first = standalone_patch(BUILD / "standalone", seed)
        self.assertEqual(len(first), 8192)
        self.assertEqual(first[-12:-6], seed)
        self.assertEqual(first[-4:], b"JUMP")
        header[0x6e] = ord("A")
        second = standalone_patch(BUILD / "standalone", board_seed(header))
        self.assertNotEqual(first[-12:-6], second[-12:-6])
        self.assertEqual(first[:-12] + first[-6:], second[:-12] + second[-6:])
        header[0x6e] = ord(".")
        with self.assertRaisesRegex(RuntimeError, "serial"):
            board_seed(header)
        with self.assertRaisesRegex(RuntimeError, "standalone"):
            standalone_patch(BUILD, seed)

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

    def test_incomplete_or_incompatible_build(self):
        # All of these files have correct individual Intel HEX checksums.
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            ihx, linker = path / "active.ihx", path / "active.map"
            original = (BUILD / ihx.name).read_text()
            layout = (BUILD / linker.name).read_text()
            linker.write_text(layout)
            ihx.write_text(original.split("\n", 1)[1])
            with self.assertRaisesRegex(RuntimeError, "coverage"):
                build_image(self.original, path)
            for loc, reason in ((0xf203, "lab channel"), (0xf24b, "poll hook"),
                                (0xf251, "region table"), (0xf2a4, "loader call")):
                with self.subTest(address=hex(loc)):
                    lines = original.splitlines()
                    for i, line in enumerate(lines):
                        record = bytearray.fromhex(line[1:])
                        addr = int.from_bytes(record[1:3], "big")
                        if addr <= loc < addr + record[0]:
                            record[4 + loc - addr] ^= 1
                            record[-1] = -sum(record[:-1]) & 255
                            lines[i] = ":" + record.hex()
                            break
                    ihx.write_text("\n".join(lines))
                    with self.assertRaisesRegex(RuntimeError, reason):
                        build_image(self.original, path)
            ihx.write_text(original)
            linker.write_text(layout.replace("_poll_link ", "_wrong_link "))
            with self.assertRaisesRegex(RuntimeError, "missing poll_link"):
                build_image(self.original, path)
            self.assertEqual(self.port.writes, 0)

    def test_cached_pair(self):
        serial = "test-fixture"
        with (
            tempfile.TemporaryDirectory() as work,
            patch("fixture.USB", Path(work)),
            patch("fixture.SERIAL_HASH", hashlib.sha256(serial.encode()).hexdigest()),
            patch("fixture.command", side_effect=AssertionError),
            redirect_stdout(io.StringIO()) as output,
        ):
            usb = Path(work)
            self.assertFalse(cached_pair())
            self.assertEqual(output.getvalue().count("missing from USB"), 2)
            (usb / "cdc_ncm").mkdir()
            (usb / "rndis_host").mkdir()
            for path in ports.PATHS:
                dev = usb / path
                dev.mkdir()
                for key, value in dict(idVendor="0711", idProduct="7500", speed="5000", serial=serial).items():
                    (dev / key).write_text(value)
                ctrl = usb / f"{path}:1.0"
                (ctrl / "net" / "test0").mkdir(parents=True)
                self.assertFalse(cached_pair())
                driver = ctrl / "driver"
                driver.symlink_to(usb / "cdc_ncm")
            self.assertTrue(cached_pair())
            self.assertIn("cdc_ncm test0", output.getvalue())
            (ctrl / "net" / "test0").rename(ctrl / "hidden")
            self.assertFalse(cached_pair())
            self.assertIn("expected one network interface here, found 0", output.getvalue())
            (ctrl / "hidden").rename(ctrl / "net" / "test0")
            driver.unlink()
            driver.symlink_to(usb / "rndis_host")
            self.assertFalse(cached_pair())
            (dev / "serial").write_text("wrong cable")
            self.assertFalse(cached_pair())
            self.assertIn("identity or speed changed", output.getvalue())
            self.assertNotIn(serial, output.getvalue())

    @patch("fixture.SERIAL_HASH", f"test-{os.getpid()}")
    def test_lock(self):
        with exclusive(), self.assertRaisesRegex(RuntimeError, "another cable operation"), exclusive():
            self.fail("double lock")

    def test_denied_lock(self):
        with patch("fixture.socket.socket") as sock:
            sock.return_value.__enter__.return_value.bind.side_effect = PermissionError("access denied")
            with self.assertRaisesRegex(RuntimeError, "cannot acquire.*access denied"), exclusive():
                self.fail("permission denied")

    @patch("fixture.SERIAL_HASH", f"test-{os.getpid()}")
    def test_disconnect_cleanup(self):
        with tempfile.TemporaryDirectory() as work:
            pair = [Path(work) / name for name in ("ss", "hs")]
            for path in pair:
                path.mkdir()
                (path / "disable").write_text("0")
            with patch.object(ports, "roots", return_value=pair), patch.object(ports.time, "sleep"):
                for sig in (signal.SIGTERM, signal.SIGHUP):
                    previous = signal.getsignal(sig)
                    with self.assertRaises(SystemExit), exclusive(), ports.disconnected("test"):
                        self.assertTrue(all((p/"disable").read_text() == "1" for p in pair))
                        signal.raise_signal(sig)
                    self.assertTrue(all((p/"disable").read_text() == "0" for p in pair))
                    self.assertEqual(signal.getsignal(sig), previous)

    def test_large_blocks(self):
        sizes = dict(tx_max="16385", rx_max="61440", dwNtbInMaxSize="61440",
                     dwNtbOutMaxSize="61440", min_tx_pkt="13313")
        with tempfile.TemporaryDirectory() as work:
            dirs = [Path(work) / side for side in ("left", "right")]
            for d in dirs:
                d.mkdir()
                for key, value in sizes.items():
                    (d / key).write_text(value)
            with self.assertRaisesRegex(RuntimeError, "interrupted"), full_blocks(dirs):
                for d in dirs:
                    self.assertEqual((d / "tx_max").read_text(), "61440")
                    (d / "min_tx_pkt").write_text("58368")
                raise RuntimeError("interrupted")
            for d in dirs:
                self.assertEqual((d / "tx_max").read_text(), sizes["tx_max"])
                self.assertEqual((d / "min_tx_pkt").read_text(), sizes["min_tx_pkt"])
            (dirs[1] / "rx_max").write_text("16384")
            with self.assertRaisesRegex(RuntimeError, "mismatched"), full_blocks(dirs):
                self.fail("undersize peer")
            self.assertEqual((dirs[0] / "tx_max").read_text(), sizes["tx_max"])


if __name__ == "__main__":
    unittest.main()
