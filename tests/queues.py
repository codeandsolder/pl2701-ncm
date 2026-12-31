"""Guest-only comparison of Linux NCM profiles under USB backpressure."""
import json
import os
from pathlib import Path
import socket
import struct
import time

from bench import QUEUE_CASES, snapshot
from fixture import command, ns, require
from tune import fitting_frames

TRACE = Path("/sys/kernel/tracing")
TYPE = 0x88b5  # local experimental EtherType, stays inside the diskless VM
REPEATS = 12


def tracer():
    """Limit the function graph to the deferred send in the guest driver."""
    command("mount", "-t", "tracefs", "none", str(TRACE))
    (TRACE / "tracing_on").write_text("0")
    (TRACE / "set_graph_function").write_text("cdc_ncm_txpath_bh")
    (TRACE / "max_graph_depth").write_text("5")
    (TRACE / "current_tracer").write_text("function_graph")


def packet_socket(name, iface, mac):
    # Only the calling guest thread changes namespace. The socket retains
    # its network namespace after the caller returns to the guest root.
    directory = next(d for d in (Path("/run/netns"), Path("/var/run/netns")) if (d / name).exists())
    with open("/proc/thread-self/ns/net", "rb") as old, (directory / name).open("rb") as net:
        os.setns(net.fileno(), os.CLONE_NEWNET)
        try:
            sock = socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM)
            # SO_SNDBUFFORCE. Allow all test frames to queue at the sender.
            sock.setsockopt(socket.SOL_SOCKET, 32, 4*1024*1024)
            sock.bind((iface, TYPE))
            sock.settimeout(1)
            return sock, (iface, TYPE, 0, 0, bytes.fromhex(mac.replace(":", "")))
        finally:
            os.setns(old.fileno(), os.CLONE_NEWNET)


def experiment(bridge, names, ifaces, macs):
    require(Path("/run/firmware-test-guest").read_text().strip() == "pl2701", "test guest only")
    ntb, divisor, remainder, alignment, frames = bridge.fw.limits
    require((divisor, remainder, alignment) == (4, 0, 4), "unexpected alignment")
    override = Path("/queue-mtu")
    mtu = int(override.read_text()) if override.is_file() else (8178 if ntb == 61440 else 1500)
    expected, caps, count = QUEUE_CASES[mtu]
    require(ntb == expected and frames in caps, f"wrong firmware for MTU {mtu}")
    capacity = fitting_frames(mtu, ntb, frames)
    padding = bytes(mtu-4)
    for name, iface in zip(names, ifaces, strict=True):
        command("ip", "-n", name, "link", "set", iface, "mtu", str(mtu))
        command(*ns(name, "sh", "-ec", f"echo 1 >/proc/sys/net/ipv6/conf/{iface}/disable_ipv6"))
        # Raise BQL only inside the VM so we reach the driver's own URB cap.
        base = f"/sys/class/net/{iface}/queues/tx-0/byte_queue_limits"
        command(*ns(name, "sh", "-ec", f"cd {base}; echo 1048576 >limit_min; echo 1048576 >limit"))
    time.sleep(.1)
    tracer()
    out = bridge.sides[0]
    received = []
    packed = []

    def observe(data):
        # The bridge validates the full NTB first. Record the numbered
        # Ethernet frames that actually got as far as the USB transport.
        ndp, = struct.unpack_from("<H", data, 10)
        length, = struct.unpack_from("<H", data, ndp+4)
        before = len(received)
        for i in range(ndp+8, ndp+length-4, 4):
            start, size = struct.unpack_from("<HH", data, i)
            if data[start+12:start+14] == TYPE.to_bytes(2, "big"):
                require(size == mtu+14 and data[start+18:start+size] == padding, "damaged frame")
                received.append(int.from_bytes(data[start+14:start+18], "big"))
        packed.append(len(received)-before)

    out.observe = observe
    sock, peer = packet_socket(names[0], ifaces[0], macs[1])
    inflight = f"/sys/class/net/{ifaces[0]}/queues/tx-0/byte_queue_limits/inflight"
    with sock:
        # Let the first completion update the byte queue limit.
        for _ in range(20):
            sock.sendto(bytes(mtu), peer)
        time.sleep(.1)
        require(len(received) == 20, "failed to warm up queue")
        for timer in (400, 40, 5):
            attr = f"/sys/class/net/{ifaces[0]}/cdc_ncm/tx_timer_usecs"
            command(*ns(names[0], "sh", "-ec", f"echo {timer} >{attr}; read n <{attr}; test $n = {timer}"))
            for iteration in range(REPEATS):
                received.clear()
                packed.clear()
                before = snapshot(names, ifaces)[0]
                (TRACE / "trace").write_text("")
                (TRACE / "tracing_on").write_text("1")
                with bridge.lock:
                    out.hold = True
                first = iteration*count
                indexes = range(first, first+count)
                for i in indexes:
                    sock.sendto(i.to_bytes(4, "big") + padding, peer)
                time.sleep(.025)
                held = len(out.out)
                during = snapshot(names, ifaces)[0]
                (TRACE / "tracing_on").write_text("0")
                queued = int(command(*ns(names[0], "sh", "-ec", f"read n <{inflight}; echo $n")))
                trace = (TRACE / "trace").read_text()
                with bridge.lock:
                    out.hold = False
                    bridge.poll(False)

                def drops(stats, initial=before["net"]["tx"]["dropped"]):
                    return stats["net"]["tx"]["dropped"] - initial

                # Account for every frame before clearing the observer for
                # the next burst. Guest scheduling can delay USB completions.
                deadline = time.monotonic() + 1
                while True:
                    time.sleep(.02)
                    if bridge.error:
                        raise bridge.error
                    after = snapshot(names, ifaces)[0]
                    if len(received)+drops(after) >= count or time.monotonic() >= deadline:
                        break
                missing = sorted(set(indexes)-set(received))
                require(held, "the USB queue did not fill")
                require(received == sorted(set(received)) and len(received)+len(missing) == count,
                        f"out of order or unexpected frame in burst {first}..{first+count-1}: {received}")
                require(len(missing) == drops(after), f"{len(missing)} missing, {drops(after)} TX drops")
                peak = max(packed, default=0)
                require(0 < peak <= capacity, f"unexpected packing at MTU {mtu}, saw {peak}, expected <= {capacity}")
                delta = {k: v-before["driver"][k] for k, v in during["driver"].items()}
                if frames != caps[0]:
                    require(not missing, f"frame-limited test lost {len(missing)} frames")
                    require(not delta["tx_reason_ntb_full"], "hit the byte limit before the frame limit")
                print("QUEUE", json.dumps(dict(
                    kernel=os.uname().release, frames=frames, mtu=mtu, timer=timer, iteration=iteration,
                    offered=count, held=held, bql_inflight=queued, max_packed=peak,
                    received=len(received), missing=len(missing),
                    first_missing=missing[0]-first if missing else None,
                    drops_held=drops(during), drops=drops(after), ntbs=delta["tx_ntbs"],
                    byte_limit=delta["tx_reason_ntb_full"], frame_limit=delta["tx_reason_max_datagram"],
                    callbacks=trace.count("cdc_ncm_txpath_bh "), submits=trace.count(" usb_submit_urb()"),
                    puts=trace.count(" usb_autopm_put_interface_async()"))), flush=True)
    (TRACE / "current_tracer").write_text("nop")
