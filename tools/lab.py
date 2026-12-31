"""Private V9b bench protocol. Volatile code and scratch only. No driver detach."""
from contextlib import contextmanager
from errno import EPIPE
import hashlib
from pathlib import Path
import sys
import time

from fixture import PATHS, device, read, require

IMAGE_SHA256 = "8ba32bbb3ed4c9dd9f34cbab59407e9ed667770b77f003c83c433382c8a6589c"
PATCH_SHA256 = "03c417d40fc3ea1e2da1fd7677d811341f4df5c27453e9edbe02b46af23ba487"
OVERLAY = slice(0xf200, 0xf390)
BUILD = Path(__file__).resolve().parents[1] / "build"


def reference(path, full=False):
    data = Path(path).read_bytes()
    if not full and len(data) == 8192:
        require(hashlib.sha256(data).hexdigest() == PATCH_SHA256, "wrong patch snapshot")
        # Preserve absolute CODE offsets. No mask ROM bytes are needed to load RAM.
        return bytes(0xe000) + data
    require(len(data) == 65536 and hashlib.sha256(data).hexdigest() == IMAGE_SHA256,
            "need original V9b lab-code.bin")
    return data


class ControlPace:
    """Space the serial requests to the one MCU shared by both plugs."""

    def __init__(self):
        self.ready_at = 0.

    @contextmanager
    def request(self, gap):
        wait = self.ready_at - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            yield
        finally:
            self.ready_at = time.monotonic() + gap


class Port:
    def __init__(self, path, pace=None):
        import usb.core
        dev = device(path)
        self.path = path
        self.pace = pace if pace is not None else ControlPace()
        self.usb = usb.core.find(idVendor=0x0711, idProduct=0x7500,
                                 bus=int(read(dev, "busnum")), address=int(read(dev, "devnum")))
        require(self.usb is not None, f"missing {path}")
        require(self.read(0xe02e, 3) == bytes.fromhex("02 f3 90") and
                self.read(0xeffe, 8) == bytes.fromhex("c0 e0 c0 d0 c0 82 c0 83") and
                self.read(0xf02b, 8) == bytes.fromhex("53 a8 7f c0 f0 c0 00 c0"),
                f"{path} expected V9b resident loader")

    def control(self, request, value, index, size):
        from usb.core import USBTimeoutError
        # A full read takes 1,024 small requests on V9b. Even a 500 µs
        # gap has seen EP0 stop answering during that sequence.
        gap = .001 if request == 0xf7 and size == 8 else .0005
        with self.pace.request(gap):
            try:
                return bytes(self.usb.ctrl_transfer(0xc0, request, value, index, size, timeout=1000))
            except USBTimeoutError as exc:
                raise TimeoutError(f"{self.path} V9b request {request:02x} timeout at {index:04x}") from exc

    def get(self, addr, size, value=6):
        return self.control(0xf7, 0x7b00 | value, addr, size)

    def descriptor(self, value, index, size):
        # The final descriptor checks immediately follow the last CODE
        # page and use the same control path on both plugs.
        with self.pace.request(.0005):
            return bytes(self.usb.ctrl_transfer(0x80, 6, value, index, size, timeout=1000))

    def read(self, addr, count, xdata=False):
        require(0 <= addr <= 65536-count and count > 0, "read out of range")
        result = bytearray()
        for start in range(addr, addr+count, 8):
            pos = min(start, 0xfff8)
            chunk = b""
            for attempt in range(3):
                try:
                    chunk = self.get(pos, 9 if xdata else 8)
                except TimeoutError:
                    if attempt == 2:
                        raise
                    time.sleep(.05)
                    continue
                if len(chunk) == 8:
                    break
                time.sleep(.005)
            require(len(chunk) == 8, f"short read at {start:#x}")
            result.extend(chunk[start-pos:])
        return bytes(result[:count])

    def xdata(self, addr, count):
        return self.read(addr, count, True)

    def page(self, index):
        require(0 <= index < 128, "invalid patch page")
        for attempt in range(3):
            try:
                data = self.control(0xf6, 0, index, 64)
            except TimeoutError:
                if attempt == 2:
                    raise
            else:
                if len(data) == 64:
                    return data
            time.sleep(.05)
        raise RuntimeError(f"{self.path} incomplete patch page {index}")

    def verify(self, addr, data, xdata=False, pages=False):
        def capture():
            if pages:
                require(addr == 0xe000 and len(data) == 8192 and not xdata, "wrong patch size")
                return b"".join(self.page(i) for i in range(128))
            return self.read(addr, len(data), xdata)

        actual = capture()
        if actual != data and not xdata:
            mismatch = [addr+i for i, (a, b) in enumerate(zip(actual, data, strict=True)) if a != b]
            print(f"{self.path} CODE mismatch at {mismatch[0]:04x} ({len(mismatch)} of {len(data)} bytes). "
                  "Checking for two matching rereads.", file=sys.stderr, flush=True)
            time.sleep(.05)
            for _ in range(2):
                actual = capture()
                if actual != data:
                    break
        if actual != data:
            i = next(i for i, v in enumerate(actual) if v != data[i])
            raise RuntimeError(f"{self.path} {'XDATA' if xdata else 'CODE'} "
                               f"{addr+i:04x} expected {data[i]:02x}, got {actual[i]:02x}")

    def state(self, selector=0):
        self.verify(0x17f0, bytes([selector, 0, 0]), True)

    def solo(self):
        speeds = (self.xdata(0xfc01, 1)[0] & 3, self.xdata(0xfe01, 1)[0] & 3)
        require(sorted(speeds) == [0, 2], "unplug the remote end before single-ended loading")

    def put(self, addr, b, extra=()):
        require(0x1600 <= addr <= 0x17f1 and 0 <= b < 256, "V9b scratch only")
        try:
            data = self.get(addr, 1, b)
        except OSError as exc:
            if addr >= 0x17f0 or not (isinstance(exc, TimeoutError) or exc.errno == EPIPE):
                raise
            data = b""
        # A short, stalled or timed-out completion may still have written the byte.
        # Only the scratch buffer is idempotent. Never replay a command.
        if not data and addr < 0x17f0:
            data = self.xdata(addr, 1)
            if data[0] != b:
                data = self.get(addr, 1, b)
        require(len(data) == 1 and data[0] in (b, *extra), f"write {addr:04x} failed {data.hex()}")

    def stage(self, addr, data, *, reuse=False):
        require(0x1600 <= addr <= 0x17f0-len(data), "stage out of bounds")
        # Consecutive profile switches usually stage the same region.
        # Read the actual scratch bytes afresh. Never infer them from CODE.
        current = self.xdata(addr, len(data)) if reuse else None
        for i, b in enumerate(data):
            if current is None or current[i] != b:
                self.put(addr+i, b)
        if self.xdata(addr, len(data)) != data:
            # Confirm a mismatch before repairing scratch. Verify the whole
            # buffer again so no commit can run with unchecked bytes.
            actual = self.xdata(addr, len(data))
            for offset, (expected, observed) in enumerate(zip(data, actual, strict=True)):
                if expected != observed:
                    self.put(addr+offset, expected)
            self.verify(addr, data, True)

    def trigger(self, selector, done):
        self.put(0x17f0, selector, (done,))
        for _ in range(100):
            value = self.xdata(0x17f0, 3)
            if value == bytes([done, 0, 0]):
                return
            require(value[0] == selector, f"loader stopped {value.hex()}")
            time.sleep(.005)
        raise TimeoutError("no response from main loop")

    def overlay(self, old, new):
        require(len(old) == len(new) == 400, "wrong overlay size")
        self.state()
        self.verify(OVERLAY.start, old)
        self.put(0x17f0, 0x50)
        self.state(0x50)
        self.stage(0x1600, new)
        self.state(0x50)
        self.trigger(0x51, 0x52)
        self.verify(OVERLAY.start, new)
        self.put(0x17f0, 0)
        self.state()


def pair(paths=PATHS):
    pace = ControlPace()
    return [Port(p, pace) for p in paths]
