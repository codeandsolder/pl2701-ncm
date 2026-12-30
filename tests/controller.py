"""s51 adapter for the guest. Bulk data deliberately bypasses the MCU."""
from pathlib import Path
import os
import re
import select
import subprocess as sp
import time

from fixture import require


def write(space, location, data):
    return [f"set memory {space} {location+i:#x} " + " ".join(
        hex(v) for v in data[i:i+16]) for i in range(0, len(data), 16)]


def read(space, location, size):
    return [f"{space}[{location+i:#x}]" for i in range(size)]


class Controller:
    def __init__(self):
        self.x = bytearray(65536)
        self.standalone = Path("/standalone").exists()
        self.rom = Path("/startup.cmd").exists()
        symbols = {key: int(addr, 16) for addr, key in re.findall(
            r"^C:\s+([0-9a-fA-F]+)\s+_(\w+)\s", Path("/active.map").read_text(), re.M)}
        self.gates = {k.removesuffix("_entry"): v for k, v in symbols.items() if k.endswith("_entry")}
        if self.standalone:
            self.wait_ep0 = symbols["wait_ep0"]
        self.sim = sp.Popen(["/s51", "-q", "-t", "52", "-c", "-", "/active.ihx"],
                            stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
        if self.rom:
            pc, sptr, up = self.run([*Path("/startup.cmd").read_text().splitlines(), "break 0xb7fe"],
                                    ["PC", "sfr[0x81]", "xram[0x17ea]"])
            require((pc, sptr, up) == (0xb7f8, 0xd4, 0), "failed ROM startup")
            return
        self.run(["fill xram 0 0xffff 0", "fill iram 0 0xff 0",
                  "set memory sfr 0x81 0xd4", "set memory sfr 0xa0 0",
                  "set memory iram 0x1f 0xfe",
                  *write("xram", 0x17e0, b"ABCDEF"),
                  "break 0x7efd", "break 0x67e7", "break 0x56" if self.standalone else "break 0xff28",
                  "break 0x42f0",
                  *write("rom", 0x500, b"\x12" + self.gates["event"].to_bytes(2, "big")),
                  "break 0x503"])

    def run(self, cmd, outputs=()):
        # A script lets uCsim finish each simulated function before issuing
        # the next command. Avoid type-ahead interrupting an active 'run'.
        lines = [*cmd, *("expression /X " + e for e in outputs), "expression /X 0x2701"]
        # s51 can still hold the previous script open after printing its
        # sentinel. Give it a new inode on every call.
        tmp = Path("/run/step.new")
        tmp.write_text("\n".join(lines)+"\n")
        tmp.replace("/run/step.cmd")
        self.sim.stdin.write(b'exec "/run/step.cmd"\n')
        self.sim.stdin.flush()
        out = b""
        start = time.monotonic()
        until = start + 2
        while b"\n0x2701\n" not in out:
            ready, _, _ = select.select([self.sim.stdout], [], [], max(0, until-time.monotonic()))
            if not ready:
                raise TimeoutError(f"s51 {cmd[-1:]} stopped replying after {out[-500:]}")
            data = os.read(self.sim.stdout.fileno(), 8192)
            require(data, "s51 exited")
            out += data
        result = [int(x, 16) for x in re.findall(rb"^0x([0-9a-fA-F]+)$", out, re.M)]
        require(b"error" not in out.lower() and len(result) == len(outputs)+1,
                f"uCsim error {out[-500:]}")
        return result[:-1]

    def invoke(self, before, pc, outputs=()):
        at, sptr, *values = self.run([*before, f"run {pc:#x}"], ["PC", "sfr[0x81]", *outputs])
        require(sptr == 0xd4, "unbalanced stack")
        return at, bytes(values)

    def bus_event(self, event):
        if self.rom:
            # USB event 1 drives the ROM through controller reset and the
            # main loop, where it dispatches event 2 or 9 to the firmware.
            require(event in (2, 9), "invalid controller reset")
            p = 1 if event == 9 else 0
            self.iteration([*write("xram", 0xfd2f + p*0x200, [0]),
                            *write("xram", 0xfc0a + p*0x200, [1]),
                            f"set bit IE{p} 1", "run 0xdf00 0xdf08"])
            return
        at, _ = self.invoke(write("iram", 7, [event]), 0x500)
        require(at == 0x503, "unexpected return from event callback")

    def poll_link(self):
        self.iteration([])

    def iteration(self, before, extra=(), resume=0xb7f8):
        for addr in (0xfc01, 0xfe01, 0xfc8e, 0xfe8e):
            before.extend(write("xram", addr, [self.x[addr]]))
        results = [(0x17e8, 3), (0x1000, 16), (0x1400, 16), (0xfd50, 3)]
        outputs = [e for addr, count in results for e in read("xram", addr, count)]
        prev = self.x[0x17e8:0x17ea]
        at, data = self.invoke(before, resume if self.rom else self.gates["poll"], [*outputs, *extra])
        require(at == (0xb7fe if self.rom else 0x42f0), "poll entry failed")
        for addr, count in results:
            self.x[addr:addr+count], data = data[:count], data[count:]
        for p in (1, 0):
            if prev[p] != self.x[0x17e8+p]:
                self.x[0xfc8e+0x200*p] = 1
                # Only the last DMA command is visible after the poll.
                if self.x[0xfd50] == 0x40 + p*16:
                    size = 8 + self.x[0x1006+0x400*p]
                    require(self.x[0xfd51:0xfd53] == bytes([size, 0]), "invalid interrupt DMA length")
        return data

    def split(self, p, setup):
        return (self.standalone and self.x[0xfc01+0x200*p] == 0x81 and
                int.from_bytes(setup[6:8], "little") > 64 and
                setup[:3] == b"\x80\x06\0" and setup[3] in (2, 7))

    def transfer(self, p, setup, data):
        # Model both controller events. Fire an actual external interrupt
        # so the ROM sets the proper setup-pending bits and endpoint modes.
        fifo, status = 0xf000 + p*0x200, 0xfc34 + p*0x200
        response = min(int.from_bytes(setup[6:8], "little"), 112) if setup[0] & 128 else 0
        for packet in ([setup, data] if data else [setup]):
            out = packet is data
            before = [*write("xram", fifo, packet),
                      *write("xram", status, [0, 0, len(packet) if out else 0, 0 if out else 0x80]),
                      *write("xram", 0xfd2f + p*0x200, [0]), *write("xram", 0xfc0a + p*0x200, [9]),
                      *write("xram", 0xfc01 + p*0x200, [self.x[0xfc01 + p*0x200]]),
                      f"set bit IE{p} 1", "run 0xdf00 0xdf08"]
            first = []
            resume = 0xb7f8
            if self.split(p, setup):
                # Capture the 64-byte first packet before the ROM reuses
                # its FIFO window. Model completion by setting status bit 5.
                resume = self.wait_ep0
                pc, *first = self.run([*before, f"run 0xb7f8 {resume:#x}"], ["PC", *read("xram", fifo, 64)])
                require(pc == resume, "expected USB 2 EP0 continuation")
                before = write("xram", status+3, [0x20])
            fields = read("xram", status, 1) + read("xram", fifo, response-len(first))
            code, *reply = self.iteration(before, fields, resume)
            reply = first + reply
        if code == 0x26:
            return 255, None
        # 0056 dispatches SET_ISOCH_DELAY to a no-op (00b0 -> 0765).
        # It leaves the setup engine's 2c command in place at 6bab.
        delay = code == 0x2c and setup[:2] == b"\0\x31" and setup[4:] == bytes(4)
        require(code in (0x20, 0x21) or delay, f"unexpected EP0 status {code:#x} for {setup.hex()}")
        if setup[:2] == b"\x80\x06" and reply:
            # Infer the simulated transfer boundary from the USB header.
            size = int.from_bytes(reply[2:4], "little") if setup[3] in (2, 7, 15) and len(reply) >= 4 else reply[0]
            reply = reply[:size]
        return len(reply), bytes(reply)

    def handle(self, p, setup, data):
        if self.rom:
            return self.transfer(p, setup, data)
        before = write("iram", 1, [0xfe, 0, 0xfe, 2*p, 0])
        before.extend(write("xram", 0x100, setup))
        before.extend(write("xram", (0x168, 0x267)[p], data))
        before.extend(write("xram", 0xfc01 + p*0x200, [self.x[0xfc01 + p*0x200]]))
        outputs = read("iram", 3, 5) + read("xram", 0x1700, 112)
        config = (self.x[0xfc01 + p*0x200] == 0x82 and setup[:4] == b"\x80\x06\0\x02")
        if config:
            outputs.extend(read("xram", 0xf000 + p*0x200, 112))
        if self.split(p, setup):
            before.extend(write("xram", 0xfc37 + p*0x200, [0x20]))
            outputs.extend(read("xram", 0xf000 + p*0x200, 64))
        at, reply = self.invoke(before, self.gates["setup"], outputs)
        regs = reply[:5]
        if at == (0x0056 if self.standalone else 0xff28):
            return 254, None
        if at == 0x67e7:
            return 255, None
        require(at == 0x7efd and regs[:2] == bytes([p, 0]) and regs[3:] == b"\x17\0",
                "unexpected ROM send arguments")
        n = regs[2]
        if config:
            require(n == 0, "SS configuration should already be in the FIFO")
            length = min(112, int.from_bytes(setup[6:8], "little"))
            return length, reply[-112:][:length]
        if self.split(p, setup):
            require(n == min(94, int.from_bytes(setup[6:8], "little"))-64, "invalid config tail")
            return n + 64, reply[-64:] + reply[5:5+n]
        return n, reply[5:5+n]

    def close(self):
        self.sim.communicate(b"quit\n", timeout=2)
        require(self.sim.returncode == 0, "s51 shutdown error")
