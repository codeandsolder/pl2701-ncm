"""Inject interruptions in the host-side loader without USB or captured ROM."""
from contextlib import redirect_stdout, redirect_stderr
import hashlib
import io
import json
from pathlib import Path
import signal
import tempfile
import unittest
from unittest.mock import patch

from fixture import exclusive
from bench import full_blocks
from image import build_image, intel_hex, read_hex, startup_image, symbols
from lab import BUILD, OVERLAY, Port
from standalone import board_seed, read_board, standalone_patch
import live
import ports
from report import trials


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
            usb = Path(work)
            dev = usb / self.port.path
            dev.mkdir()
            control = usb / (self.port.path + ":1.0")
            (control / "net/usb0").mkdir(parents=True)
            (usb / (self.port.path + ":1.1")).mkdir()
            start = symbols(BUILD / "active.map")["ncm_config"]
            cfg = self.image[start:start+112]
            descriptor = dev / "descriptors"
            descriptor.write_bytes(bytes(18) + cfg)
            with patch.object(live, "USB", usb), patch.object(live, "device", return_value=dev):
                with self.assertRaisesRegex(RuntimeError, "cdc_ncm"):
                    live.check_binding(self.ports, self.image, BUILD)
                (control / "driver").symlink_to(usb / "cdc_ncm")
                live.check_binding(self.ports, self.image, BUILD)
                descriptor.write_bytes(bytes(18) + cfg[:-1])
                with self.assertRaisesRegex(RuntimeError, "stale"):
                    live.check_binding(self.ports, self.image, BUILD)
                descriptor.write_bytes(bytes(18) + cfg)
                (usb / (self.port.path + ":1.2")).mkdir()
                with self.assertRaisesRegex(RuntimeError, "interfaces"):
                    live.check_binding(self.ports, self.image, BUILD)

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
        live.switch(self.ports, self.original, second, self.image, BUILD, BUILD)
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

    def test_lock(self):
        with exclusive(), self.assertRaises(RuntimeError), exclusive():
            self.fail("double lock")

    def test_disconnect_cleanup(self):
        previous = signal.getsignal(signal.SIGTERM)
        with tempfile.TemporaryDirectory() as work:
            pair = [Path(work) / name for name in ("ss", "hs")]
            for path in pair:
                path.mkdir()
                (path / "disable").write_text("0")
            with patch.object(ports, "roots", return_value=pair), patch.object(ports.time, "sleep"):
                with self.assertRaises(SystemExit), exclusive(), ports.disconnected("test"):
                    self.assertTrue(all((p/"disable").read_text() == "1" for p in pair))
                    signal.raise_signal(signal.SIGTERM)
                self.assertTrue(all((p/"disable").read_text() == "0" for p in pair))
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)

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


class Reporting(unittest.TestCase):
    def test_duplex_window(self):
        opts = dict(driver="veth", seconds=5, mtu=1500, streams=1, repeat=1,
                    directions=["both"], udp_mbps=200, udp_length=1448)
        rtt = dict(mean=0.1, p95=0.2, lost=0)

        def counters(value):
            c = dict(bytes=value, dropped=0, errors=0)
            return dict(net=dict(rx=c, tx=c), driver={})

        fwd = dict(seconds=5.0, bytes=125_000_000, packets=90000, lost_packets=7, sender=False)
        rev = dict(seconds=5.0, bytes=100_000_000, packets=80000, lost_packets=10, sender=False)
        data = [dict(kind="fixture", args=opts), dict(kind="idle", rtt=rtt),
                dict(kind="test", direction="both", gbps=0.36, rtt=rtt, busy_cores=0.9,
                     before=[counters(0)]*2, after=[counters(150_000_000)]*2, retrans=None,
                     intervals=[{"sum": {"seconds": 1.0}}]*6,
                     summary=dict(sum_received=fwd, sum_received_bidir_reverse=rev))]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "bench.jsonl"

            def read_trial():
                path.write_text("".join(json.dumps(obj)+"\n" for obj in data))
                row, = trials(path)
                return row

            row = read_trial()
            self.assertEqual((row["gbps"], row["fwd_gbps"], row["rev_gbps"]), (0.36, 0.2, 0.16))
            self.assertEqual((row["udp_lost"], row["udp_loss_pct"]), (17, 0.01))
            self.assertIsNone(row["retransmits"])
            for value in (5.2, 4.8):
                rev["seconds"] = value
                with self.assertRaisesRegex(RuntimeError, "window"):
                    read_trial()
            rev["seconds"] = 5.0
            data[-1]["intervals"].pop()
            with self.assertRaisesRegex(RuntimeError, "interval"):
                read_trial()


if __name__ == "__main__":
    unittest.main()
