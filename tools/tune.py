"""Adapt Linux NCM batching to local traffic until interrupted."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import select
import signal
import sys
import time

from fixture import read, require

# (timer in µs, enter at this rate, stay until below this rate).
# The gap between rates avoids flipping the timer near a boundary.
BANDS = ((400, 140_000, 110_000), (80, 90_000, 75_000), (40, 40_000, 32_000))
# Zero makes the driver send the first burst one frame at a time until
# the next sample. The shortest nonzero timer can still fill a block.
IDLE_US = 5


def fitting_frames(mtu, tx_max, frames):
    """Full untagged frames per NTB16 with this already negotiated limit."""
    # Linux reserves space for the *entire* pointer table up front, even
    # when only a few of the entries will be used. The first allocation
    # also checks room for a full alignment unit. Only the next packet
    # requires rounding the preceding packet's end up to four bytes.
    space = tx_max - (24 + 4*frames)
    packet = mtu + 14 + 2
    if space < packet + 4:
        return 0
    stride = (packet+3) // 4 * 4
    return min(frames, 1 + (space-packet) // stride)


def check_batch_size(mtu, tx_max, frames, advertised=None):
    """Warn when the Linux driver runs out of bytes before the advertised frame count."""
    fit = fitting_frames(mtu, tx_max, frames)
    if fit < frames:
        unit = "packet fits" if fit == 1 else "packets fit"
        if advertised and advertised > tx_max and fitting_frames(mtu, advertised, frames) == frames:
            hint = (f"All {frames} fit at {advertised} bytes. Check both receivers before increasing TX "
                    "(--full-ntb on the paired bench).")
        else:
            # A smaller table itself frees space. For example, at MTU
            # 7648 two frames fit with two entries, but only one with ten.
            cap = next((n for n in range(frames-1, 0, -1) if fitting_frames(mtu, tx_max, n) == n), 0)
            hint = (f"At this MTU a firmware limit of {cap} would fit." if cap
                    else "Lower the MTU on both hosts.")
        print(f"At MTU {mtu}, only {fit} full {unit} in {tx_max} bytes. "
              f"The firmware allows {frames}. Linux can drop packets when its USB queue fills. {hint}",
              file=sys.stderr)


def timer_for(tx, rx, bytes_per_sec, current):
    """Choose microseconds from TX/RX packets per second and combined bytes per second."""
    if tx < (2_000 if current > IDLE_US else 4_000):
        return IDLE_US
    # A busy receiver can be sending small TCP ACKs. Flushing these in
    # tiny batches also limits the rate of the much larger incoming flow.
    # Jumbo traffic can fill the link at fewer than 40k packets/s.
    # Count the combined byte rate in full-sized Ethernet frames/s too.
    pressure = max(tx, rx, bytes_per_sec / 1514)
    for timer, enter, stay in BANDS:
        if pressure >= (stay if current >= timer else enter):
            return timer
    # A busy stream of small packets or a one-way sender can often put
    # three packets in a block at 15 µs. Keep 10 µs for larger two-way
    # exchanges. Use separate entry and exit thresholds at the boundary.
    if tx >= (20_000 if current >= 15 else 22_000):
        mean_limit = 1024 if current == 15 else 896
        ratio = 16 if current == 15 else 32
        if bytes_per_sec <= mean_limit * (tx+rx) or tx > ratio * rx:
            return 15
    return 10


def number(file):
    return int(os.pread(file.fileno(), 64, 0))


def set_timer(file, value):
    data = str(value).encode()
    require(os.pwrite(file.fileno(), data, 0) == len(data) and number(file) == value,
            "driver did not accept the requested timer")


def adapt(timer, tx, rx, tx_bytes, rx_bytes, stopping, ready=None):
    # Pin the sysfs attributes across renames. Never follow a reused
    # interface name to another device during cleanup.
    try:
        fcntl.flock(timer, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise RuntimeError("Another tuner is already running on this interface.") from exc
    original = number(timer)
    current = IDLE_US
    pending = None
    changes = 0
    durations = {}
    last_tx, last_rx = number(tx), number(rx)
    last_bytes = number(tx_bytes) + number(rx_bytes)
    start = time.monotonic()
    try:
        if original != current:
            set_timer(timer, current)
        if ready:
            ready()
        while not stopping():
            sent, received = number(tx), number(rx)
            traffic = number(tx_bytes) + number(rx_bytes)
            now = time.monotonic()
            elapsed = now - start
            durations[current] = durations.get(current, 0.) + elapsed
            target = timer_for((sent-last_tx) / elapsed, (received-last_rx) / elapsed,
                               (traffic-last_bytes) / elapsed, current)
            last_tx, last_rx, last_bytes, start = sent, received, traffic, now
            if target != current:
                require(number(timer) == current, "timer changed by another process")
                pending = target
                set_timer(timer, target)
                current, pending = target, None
                changes += 1
    finally:
        # A store can succeed even if its readback fails. In that case
        # the timer may still hold either of the two values we requested.
        actual = number(timer)
        if actual != original and actual in (current, pending):
            set_timer(timer, original)
    return dict(original_us=original, restored_us=number(timer), changes=changes,
                seconds_by_timer={k: round(v, 4) for k, v in durations.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("interface")
    parser.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    require(Path(args.interface).name == args.interface and args.interface not in ("", ".."),
            "expected one interface name")
    dev = (Path("/sys/class/net") / args.interface).resolve(strict=True)
    usb = (dev / "device").resolve(strict=True)
    require((usb / "driver").resolve().name == "cdc_ncm" and
            (read(usb.parent, "idVendor"), read(usb.parent, "idProduct")) == ("0711", "7500"),
            "expected a PL2701 cdc_ncm interface")
    ncm = dev / "cdc_ncm"
    frames = int(read(ncm, "wNtbOutMaxDatagrams"))
    require(frames > 1, "single-frame firmware already sends immediately")
    if not args.managed:
        check_batch_size(int(read(dev, "mtu")), int(read(ncm, "tx_max")), frames,
                         int(read(ncm, "dwNtbOutMaxSize")))
    done = False

    def stop(signum, frame):
        nonlocal done
        done = True

    def stopping():
        # A pipe closes if the benchmark exits, including abnormal exits.
        inputs = [sys.stdin] if args.managed else []
        return done or bool(select.select(inputs, [], [], .01)[0])

    def ready():
        if args.managed:
            print("ready", flush=True)
        else:
            print(f"Adapting NCM batching on {args.interface}. Press Ctrl+C to restore the previous timer.",
                  flush=True)

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, stop)
    with (
        (ncm / "tx_timer_usecs").open("r+b", buffering=0) as timer,
        (dev / "statistics/tx_packets").open("rb", buffering=0) as tx,
        (dev / "statistics/rx_packets").open("rb", buffering=0) as rx,
        (dev / "statistics/tx_bytes").open("rb", buffering=0) as tx_bytes,
        (dev / "statistics/rx_bytes").open("rb", buffering=0) as rx_bytes,
    ):
        result = adapt(timer, tx, rx, tx_bytes, rx_bytes, stopping, ready)
    if args.managed:
        print(json.dumps(result), flush=True)
        return
    if result["original_us"] == result["restored_us"]:
        print(f"Restored {args.interface} to {result['original_us']} µs after {result['changes']} timer changes.")
    else:
        print(f"Another process changed {args.interface}. Left the timer at {result['restored_us']} µs.")
    for timer, seconds in sorted(result["seconds_by_timer"].items()):
        print(f"{seconds:8.2f} s at {timer} µs")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as exc:
        sys.exit(f"Cannot adjust the NCM timer. {exc}")
