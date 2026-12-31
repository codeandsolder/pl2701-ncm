"""Two USB/IP loopback devices, run only by the diskless test guest."""
from collections import deque
import errno
from itertools import pairwise
import json
from pathlib import Path
import socket
import struct
import threading
import time
import traceback

from autolink import test
from bench import ping_samples, snapshot
from check import traffic
from controller import Controller
from fixture import command, ns, require

VHCI = Path("/sys/devices/platform/vhci_hcd.0")
HS = Path("/high-speed").exists()
PACKET = 512 if HS else 1024
LARGE = Path("/large").exists() or Path("/jumbo").exists()
# Stand-ins for board descriptors provided by the immutable ROM.
DEVICE = bytes.fromhex("12 01 00 03 ef 02 01 09 11 07 00 75 00 01 01 02 03 01")
BOS = bytes.fromhex("05 0f 16 00 02 07 10 02 02 00 00 00 0a 10 03 00 0e 00 01 0a ff 07")
ROM = {0x0100: DEVICE, 0x0f00: BOS, 0x0300: bytes.fromhex("04 03 09 04")}
for index, text in enumerate(("Test", "NCM cable", "PL2701-VM"), 0x0301):
    ROM[index] = bytes([2+2*len(text), 3]) + text.encode("utf-16le")


class Firmware(Controller):
    def control(self, p, setup, data):
        kind, op, value, _, length = struct.unpack("<BBHHH", setup)
        n, answer = self.handle(p, setup, data)
        if n == 254:
            require(not self.rom, "unexpected return to simulated ROM")
            if kind == 128 and op == 6:
                require(not self.standalone or value == 0xf00, "missing standalone descriptor")
                return ROM.get(value, b"")[:length] or None
            if (kind, op) == (128, 8):
                return b"\x01"
            if kind & 0x80:
                return bytes(length)
            return b""
        if n == 255:
            return None
        if (kind, op) == (0xa1, 0x80) and n == 28:
            require(answer[2:4] == b"\1\0" and answer[4:14] == answer[16:26], "asymmetric NTB16 parameters")
            limits = struct.unpack_from("<IHHHH", answer, 16)
            require(getattr(self, "limits", limits) == limits, "peer has different NTB limits")
            self.limits = limits
        if (kind, op, value) == (128, 6, 0x200) and n >= 9 and n == int.from_bytes(answer[2:4], "little"):
            pos = 0
            while pos < n:
                require(2 <= answer[pos] <= n-pos, "invalid descriptor length")
                if answer[pos:pos+3] == b"\x0d\x24\x0f":
                    self.segment = int.from_bytes(answer[pos+8:pos+10], "little")
                pos += answer[pos]
        return answer


def check_block(data, limits, segment):
    """Validate the single, no-CRC NDP16 produced by the Linux driver."""
    limit, divisor, remainder, alignment, maximum = limits
    header, size, _, total, ndp = struct.unpack_from("<4sHHHH", data)
    require(header == b"NCMH" and size == 12 and len(data) == total <= limit, "bad NTH16")
    require(ndp >= size and ndp % alignment == 0, "NDP location")
    signature, length, following = struct.unpack_from("<4sHH", data, ndp)
    require(signature == b"NCM0" and length >= 16 and length % 4 == 0 and not following, "bad NDP16")
    stop = ndp + length
    require(stop <= total and data[stop-4:stop] == b"\0\0\0\0", "missing NDP terminator")
    count = (length - 12) // 4
    require(1 <= count <= maximum, "frame count")
    # Linux normally lists packets in byte order after the NDP. The
    # previous end then suffices to check them all for overlap.
    entries = data[ndp+8:stop-4]
    previous = stop
    ordered = True
    for start, amount in struct.iter_unpack("<HH", entries):
        end = start+amount
        if not (14 <= amount <= segment and end <= total):
            raise RuntimeError("Ethernet frame size")
        if (start+14) % divisor != remainder:
            raise RuntimeError("misaligned datagram payload")
        if start < previous:
            ordered = False
        previous = end
    if not ordered:
        # A legal block may also place data before the NDP or out of order.
        ranges = [(0, size), (ndp, stop)]
        ranges.extend((p, p+n) for p, n in struct.iter_unpack("<HH", entries))
        ranges.sort()
        require(all(a[1] <= b[0] for a, b in pairwise(ranges)), "overlapping NTB contents")
    return count


class Bridge:
    def __init__(self):
        self.fw = Firmware()
        self.lock = threading.Lock()
        self.error = None
        self.sides = [None, None]

    def poll(self, control=True):
        if control:
            self.fw.poll_link()
            x = self.fw.x
            for p, side in enumerate(self.sides):
                if not side:
                    continue
                busy = 0xfc8e + 0x200*p
                count = x[0x17e8+p]
                if count != side.count:
                    x[busy] = 1
                    if not side.irq:
                        continue
                    seq, length = side.irq.popleft()
                    src = 0x1000 + p*0x400
                    size = 8 + x[src+6]
                    require(size <= length, "interrupt buffer too small")
                    side.reply(seq, bytes(x[src:src+size]))
                    side.count = count
                    x[busy] = 0
        if not self.fw.x[0x17ea]:
            return
        for p, side in enumerate(self.sides):
            if side is None:
                continue
            peer = self.sides[1-p]
            while peer and side.out and peer.rx and not side.hold:
                seq, data, zlp = side.out.popleft()
                dst, capacity = peer.rx.popleft()
                require(len(data) <= capacity, "oversize forwarded NTB")
                # The model forwards one NTB per URB. A smaller transfer
                # ending in a full packet must have an explicit terminator.
                require(len(data) == capacity or len(data) % PACKET or zlp,
                        "no short packet or ZLP before end of receive buffer")
                side.frames += check_block(data, self.fw.limits, self.fw.segment)
                if side.observe:
                    side.observe(data)
                side.biggest = max(side.biggest, len(data))
                peer.reply(dst, data)
                side.reply(seq, actual=len(data))
                side.blocks += 1


# USB/IP command header, transfer flags and length, three unused fields
# and the setup packet. An unlink uses the flags slot for the target ID.
REQUEST = struct.Struct("!7I12x8s")


class Side:
    def __init__(self, bridge, p, vport, high=HS):
        self.bridge, self.p, self.vport = bridge, p, vport
        self.irq, self.rx, self.out = deque(), deque(), deque()
        self.blocks = self.frames = self.biggest = 0
        self.hold, self.observe = False, None
        self.closing = False
        with bridge.lock:
            bridge.fw.bus_event(9 if p else 2)
            self.count = bridge.fw.x[0x17e8+p]
            bridge.sides[p] = self
            bridge.fw.x[0xfc01+0x200*p] = 0x81 if high else 0x82
            bridge.fw.x[0xfc8e+0x200*p] = 0
        # The kernel owns one end of this loopback connection after attach.
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            with socket.create_connection(listener.getsockname()) as client:
                client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.sock, _ = listener.accept()
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.worker = threading.Thread(target=self.process, daemon=True)
                self.worker.start()
                (VHCI / "attach").write_text(f"{vport} {client.fileno()} {65537+p} {3 if high else 5}")

    def disconnect(self):
        with self.bridge.lock:
            self.closing = True
            self.bridge.sides[self.p] = None
            self.bridge.fw.x[0xfc01+0x200*self.p] = 0x80
            self.bridge.poll()
        (VHCI / "detach").write_text(str(self.vport))
        self.worker.join(timeout=2)
        require(not self.worker.is_alive(), "USB disconnect stalled")
        self.sock.close()

    def reply(self, seq, data=b"", status=0, actual=None):
        size = len(data) if actual is None else actual
        self.sock.sendall(struct.pack("!II12xiI20x", 3, seq, status, size) + data)

    def packet(self, request, data):
        cmd, seq, _, direction, ep, flags, length, setup = request
        if cmd == 2:
            target = flags
            status = 0
            for queue in (self.rx, self.out, self.irq):
                item = next((item for item in queue if item[0] == target), None)
                if item:
                    queue.remove(item)
                    status = -errno.ECONNRESET
            self.sock.sendall(struct.pack("!II12xi24x", 4, seq, status))
            return
        require(cmd == 1, "unknown request")
        if ep == 0:
            answer = self.bridge.fw.control(self.p, setup, data)
            print("EP0", round(time.monotonic(), 4), self.p, setup.hex(),
                  len(answer) if answer is not None else "stall")
            if answer is None:
                self.reply(seq, status=-errno.EPIPE)
            else:
                self.reply(seq, answer, actual=len(answer) if direction else len(data))
        elif (ep, direction) == (9, 1):
            self.rx.append((seq, length))
        elif (ep, direction) == (1, 1):
            self.irq.append((seq, length))
        elif (ep, direction) == (8, 0):
            self.out.append((seq, data, bool(flags & 0x40)))  # URB_ZERO_PACKET
        else:
            raise RuntimeError(f"unknown endpoint {ep} {direction}")

    def process(self):
        try:
            while True:
                head = self.sock.recv(REQUEST.size, socket.MSG_WAITALL)
                if not head:
                    return
                if len(head) != REQUEST.size:
                    require(self.closing, "incomplete USB/IP header")
                    return
                request = REQUEST.unpack(head)
                cmd, _, _, direction, ep, _, length, _ = request
                size = length if cmd == 1 and not direction else 0
                data = self.sock.recv(size, socket.MSG_WAITALL) if size else b""
                with self.bridge.lock:
                    if self.closing:
                        return
                    if len(data) != size:
                        raise RuntimeError("incomplete USB/IP payload")
                    self.packet(request, data)
                    self.bridge.poll(cmd == 1 and ep in (0, 1))
        except Exception as exc:
            if self.closing and isinstance(exc, OSError):
                return
            self.bridge.error = exc
            traceback.print_exc()


def wait_for(bridge, condition):
    for _ in range(600):
        if bridge.error:
            raise bridge.error
        if condition():
            return
        time.sleep(.05)
    raise RuntimeError(f"guest timed out\n{(VHCI/'status').read_text()}\n{command('ip','-br','link')}")


def timer_test(names, ifaces, frames):
    """Measure sparse traffic through the real Linux driver in the USB/IP guest."""
    for timer in (400, 40, 0, 400):
        for name, iface in zip(names, ifaces, strict=True):
            attr = f"/sys/class/net/{iface}/cdc_ncm/tx_timer_usecs"
            command(*ns(name, "sh", "-ec", f"echo {timer} >{attr}; read n <{attr}; test $n = {timer}"))
        before = snapshot(names, ifaces)
        rtt = ping_samples(names[0], "192.0.2.2", 10)
        after = snapshot(names, ifaces)
        timeouts = [b["driver"]["tx_reason_timeout"] - a["driver"]["tx_reason_timeout"]
                    for a, b in zip(before, after, strict=True)]
        require(not rtt["lost"], "sparse ICMP loss")
        if frames == 1 or timer == 0:
            require(timeouts == [0, 0], "unexpected aggregation timer")
        else:
            require(min(timeouts) > 0, "missing aggregation timer")
        print("Guest ping", frames, "frames,", timer, "us", json.dumps(rtt), "timer flushes", timeouts)


def main():
    require(Path("/run/firmware-test-guest").read_text().strip() == "pl2701", "test guest only")
    vports = [int(line.split()[1]) for line in (VHCI/"status").read_text().splitlines()
              if line.startswith("hs" if HS else "ss")]
    bridge = Bridge()
    interfaces = Path("/sys/class/net")
    ifaces = [None, None]
    configs = [None, None]
    names = ["left", "right"]
    macs = []
    for name in names:
        command("ip", "netns", "add", name)
        command("ip", "-n", name, "link", "set", "lo", "up")

    def bind(p, high=HS):
        name = names[p]
        wait_for(bridge, lambda: any(interfaces.glob("usb*")))
        iface, = [d.name for d in interfaces.glob("usb*")]
        ifaces[p] = iface
        dev = interfaces/iface
        driver = (dev/"device/driver").resolve().name
        configs[p] = (dev/"device").resolve().parent / "bConfigurationValue"
        require("vhci_hcd.0" in configs[p].parts, "only operate on guest ports")
        rate = (configs[p].parent / "speed").read_text().strip()
        require(rate == ("480" if high else "5000"), f"unexpected USB speed {rate}")
        mac = (dev/"address").read_text().strip()
        print(name, iface, driver, mac)
        require(driver == "cdc_ncm", "missing NCM")
        status, = json.loads(command("ip", "-j", "-d", "link", "show", "dev", iface))
        require(status["max_mtu"] == (1500 if high else 8178), "wrong driver MTU limit")
        if LARGE:
            directory = dev / "cdc_ncm"
            rx = int((directory/"rx_max").read_text())
            print("Host NTB limits", rx, int((directory/"tx_max").read_text()))
            require(rx == 61440, "host did not retain the fixed NTB receive limit")
            (directory/"tx_max").write_text("61440")
            require(int((directory/"tx_max").read_text()) == rx, "could not set tx_max")
        if len(macs) == p:
            macs.append(mac)
        require(macs[p] == mac, "unstable MAC")
        command("ip", "link", "set", iface, "netns", name)
        command("ip", "-n", name, "link", "set", iface, "up")

    def attach(p):
        Side(bridge, p, vports[p])
        bind(p)

    def carrier(p):
        return "LOWER_UP" in command("ip", "-n", names[p], "-o", "link", "show", "dev", ifaces[p])

    def connected():
        return carrier(0) and carrier(1)

    def addresses(p):
        name, dev = names[p], ifaces[p]
        command("ip", "-n", name, "addr", "add", f"192.0.2.{p+1}/30", "dev", dev)
        command("ip", "-n", name, "addr", "add", f"fd27:1::{p+1}/64", "dev", dev, "nodad")

    attach(0)
    require(not carrier(0), "false carrier before attaching the peer")
    if HS:
        # A SuperSpeed receiver sees each full High Speed packet as short.
        # The two interfaces must enumerate but remain disconnected.
        ss = next(int(line.split()[1]) for line in (VHCI/"status").read_text().splitlines() if line.startswith("ss"))
        Side(bridge, 1, ss, high=False)
        bind(1, high=False)
        time.sleep(.15)
        require(not bridge.fw.x[0x17ea] and not carrier(0) and not carrier(1), "false mixed-speed link")
        print("Mixed ports stayed down")
        bridge.sides[1].disconnect()
        wait_for(bridge, lambda: ifaces[1] not in command("ip", "-n", names[1], "-br", "link"))
    attach(1)
    require(macs[0] != macs[1], "duplicate MAC")
    wait_for(bridge, connected)
    if Path("/queues.py").is_file():
        from queues import experiment
        experiment(bridge, names, ifaces, macs)
        for side in tuple(bridge.sides):
            side.disconnect()
        bridge.fw.close()
        return
    test(names, ifaces)
    for p in (0, 1):
        expected = "Speed: 200Mb/s" if HS else "Speed: 2500Mb/s"
        require(expected in command(*ns(names[p], "ethtool", ifaces[p])), "missing speed event")
        addresses(p)
    if Path("/timers").is_file():
        timer_test(names, ifaces, bridge.fw.limits[-1])
    if Path("/tuning.py").is_file():
        from tuning import compare
        compare(names, ifaces, bridge.fw.limits)
        for side in tuple(bridge.sides):
            side.disconnect()
        bridge.fw.close()
        return
    traffic(names, ifaces, 1500, 2**23 if HS else 2**20)
    for p in (1, 0):
        # A configured device can lose its data alternate setting without
        # a physical disconnect. Send real SET_CONFIGURATIONs through Linux.
        configs[p].write_text("0")
        wait_for(bridge, lambda peer=1-p: not carrier(peer))
        require(not bridge.fw.x[0x17ea], "stale link after unconfigure")
        configs[p].write_text("1")
        bind(p)
        addresses(p)
        wait_for(bridge, connected)
        traffic(names, ifaces, 1500, 2**19)
        print("Reconfigured", names[p])
    for p in (0, 1):
        bridge.sides[p].disconnect()
        wait_for(bridge, lambda peer=1-p: not carrier(peer))
        wait_for(bridge, lambda side=p: ifaces[side] not in command("ip", "-n", names[side], "-br", "link"))
        attach(p)
        addresses(p)
        wait_for(bridge, connected)
        traffic(names, ifaces, 1500, 2**19)
        print("Reconnected", names[p])
    for mtu in (() if HS else (3750, 7500, 7628, bridge.fw.segment-14)):
        for name, iface in zip(names, ifaces, strict=True):
            command("ip", "-n", name, "link", "set", iface, "mtu", str(mtu))
        traffic(names, ifaces, mtu, 2**20)
        print("Verified MTU", mtu)
    print("Forwarded NTBs", [s.blocks for s in bridge.sides])
    print("Checked Ethernet frames", [s.frames for s in bridge.sides])
    print("Maximum NTB sizes", [s.biggest for s in bridge.sides])
    if Path("/latency").is_file():
        require(bridge.fw.limits[-1] == 1 and all(s.blocks == s.frames > 0 for s in bridge.sides),
                "expected one Ethernet frame per transfer on both ports")
        for side in snapshot(names, ifaces):
            driver = side["driver"]
            require(driver["tx_reason_timeout"] == 0 and
                    driver["tx_reason_max_datagram"] == driver["tx_ntbs"] > 0,
                    "Linux waited for a batch on the single-frame profile")
    if LARGE:
        require(all(s.biggest > 16384 for s in bridge.sides), "large transfers were not exercised")
    require(not bridge.error, "bridge failed")
    for side in tuple(bridge.sides):
        side.disconnect()
    bridge.fw.close()


if __name__ == "__main__":
    main()
