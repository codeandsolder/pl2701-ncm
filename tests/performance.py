"""Exercise the batching controller and benchmark reports without root or a cable."""
from contextlib import contextmanager, nullcontext, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bench import (DATAGRAMS, NCM_COUNTERS, adaptive_timer, emit, latency, link_counters, measure, queue_cap, queue_drops,
                   socket_sizes, stream_rates, tuning, udp_rate, udp_stats, workloads)
from check import (BURSTS, DOWNLOADS, FOLLOWUP_MS, GAP_MS, REPLIES, check, exchanges, followups, followup_schedule,
                   stream, transactions)
from guest import Side, check_block
from report import (check_pings, check_summary, check_trials, probe_results, queue_trials, request_summary,
                    request_trials, return_traffic, summary, timer_cost, timer_summary, timer_trials, trials,
                    tuning_summary, tuning_trials)
import tune
import vm


class BlockValidation(unittest.TestCase):
    def test_usbip_stream(self):
        def replay(stream):
            packets, polls = [], []
            bridge = SimpleNamespace(lock=nullcontext(), poll=polls.append, error=None)
            source = io.BytesIO(stream)
            rx = SimpleNamespace(recv=lambda size, flags: source.read(size))
            side = SimpleNamespace(sock=rx, bridge=bridge, closing=False,
                                   packet=lambda fields, data: packets.append((fields, data)))
            with redirect_stderr(io.StringIO()):
                Side.process(side)
            if bridge.error:
                raise bridge.error
            return packets, polls

        payload = bytes(range(256))*6
        out = struct.pack("!7I20x", 1, 1, 0, 0, 8, 0, len(payload))
        incoming = struct.pack("!7I20x", 1, 2, 0, 1, 9, 0, 15360)
        unlink = struct.pack("!7I20x", 2, 3, 0, 0, 0, 2, 17)
        setup = struct.pack("!7I12x8s", 1, 4, 0, 0, 0, 0, 0, bytes(range(8)))
        packets, polls = replay(out + payload + incoming + unlink + setup)
        self.assertEqual([data for _, data in packets], [payload, b"", b"", b""])
        self.assertEqual(packets[2][0][5], 2)
        self.assertEqual(packets[3][0][-1], bytes(range(8)))
        self.assertEqual(polls, [False, False, False, True])
        with self.assertRaisesRegex(RuntimeError, "USB/IP header"):
            replay(incoming[:-1])
        with self.assertRaisesRegex(RuntimeError, "USB/IP payload"):
            replay(out + payload[:-1])

    def test_packet_placement(self):
        def block(*entries, ndp=12):
            data = bytearray(256)
            struct.pack_into("<4sHHHH", data, 0, b"NCMH", 12, 0, len(data), ndp)
            struct.pack_into("<4sHH", data, ndp, b"NCM0", 12+4*len(entries), 0)
            for i, entry in enumerate(entries):
                struct.pack_into("<HH", data, ndp+8+4*i, *entry)
            return check_block(data, (15360, 4, 0, 4, 2), 1514)

        self.assertEqual(block((34, 64), (98, 64)), 2)
        self.assertEqual(block((98, 64), (34, 64)), 2)
        self.assertEqual(block((14, 64), (78, 64), ndp=144), 2)
        self.assertEqual(block((14, 64), (102, 64), ndp=80), 2)
        for entries, error in (
            ([(34, 65), (98, 64)], "overlap"),
            ([(98, 64), (34, 65)], "overlap"),
            ([(2, 14)], "overlap"),
            ([(26, 64)], "overlap"),
            ([(34, 64), (96, 64)], "misaligned"),
            ([(34, 13)], "frame size"),
            ([(242, 15)], "frame size"),
            ([(42, 64), (106, 64), (170, 64)], "frame count"),
        ):
            with self.subTest(entries=entries), self.assertRaisesRegex(RuntimeError, error):
                block(*entries)


class Integrity(unittest.TestCase):
    def test_fragmented_stream_and_tail(self):
        sizes = (1, 7, 37, 512, 1024, 4095, 65537, 1048576-7, 17)
        length = sum(sizes)

        def transfer(mode, contents=b""):
            wire = io.BytesIO(contents)
            with patch("check.socket.socket") as connection, redirect_stdout(io.StringIO()):
                peer = connection.return_value.__enter__.return_value
                peer.sendall.side_effect = wire.write
                peer.accept.return_value = (connection.return_value, None)
                peer.recv_into.side_effect = lambda data: wire.readinto(data[:8191])
                peer.recv.side_effect = wire.read
                stream(mode, "192.0.2.1", length, 7)
            return wire.getvalue()

        data = transfer("tx")
        self.assertEqual(len(data), length)
        start = 0
        for i, size in enumerate(sizes):
            self.assertEqual(data[start:start+min(8, size)], i.to_bytes(8, "little")[:size])
            start += size
        transfer("rx", data)
        for wrong, error in ((data[:-1], "unexpected end"), (data+b"x", "beyond"),
                             (data[:-1]+bytes([data[-1] ^ 1]), "mismatch at block 8")):
            with self.assertRaisesRegex(RuntimeError, error):
                transfer("rx", wrong)


class Tuning(unittest.TestCase):
    def setUp(self):
        # A sysfs store replaces the numeric value even when the new
        # string has fewer digits. Emulate it with our regular files.
        write = tune.set_timer

        def store(file, value):
            file.truncate(0)
            write(file, value)

        self.enterContext(patch.object(tune, "set_timer", store))

    def test_batch_size_warning(self):
        messages = io.StringIO()
        with redirect_stderr(messages):
            tune.check_batch_size(1500, 15360, 10)
            tune.check_batch_size(3750, 15360, 4)
            tune.check_batch_size(7500, 15360, 2)
            for mtu, frames in ((1512, 10), (3812, 4), (7648, 2)):
                tune.check_batch_size(mtu, 15360, frames)
            tune.check_batch_size(8178, 61440, 7)
            self.assertEqual(messages.getvalue(), "")
            tune.check_batch_size(7500, 15360, 10)
            tune.check_batch_size(1500, 16385, 40)
        self.assertIn("only 2 full packets", messages.getvalue())
        self.assertIn("only 10 full packets", messages.getvalue())
        for mtu, frames in ((1513, 10), (3813, 4), (7649, 2)):
            with self.subTest(mtu=mtu), redirect_stderr(io.StringIO()) as warning:
                tune.check_batch_size(mtu, 15360, frames)
                self.assertIn(f"only {frames-1} full", warning.getvalue())
        with redirect_stderr(io.StringIO()) as warning:
            tune.check_batch_size(7648, 15360, 10, 15360)
            self.assertIn("only 1 full packet fits", warning.getvalue())
            self.assertIn("firmware limit of 2", warning.getvalue())
        with redirect_stderr(io.StringIO()) as warning:
            tune.check_batch_size(1500, 16385, 40, 61440)
            self.assertIn("All 40 fit at 61440 bytes", warning.getvalue())
            self.assertIn("--full-ntb", warning.getvalue())
        with redirect_stderr(io.StringIO()) as warning:
            tune.check_batch_size(8178, 8225, 1)
            self.assertIn("Lower the MTU", warning.getvalue())

    def test_reserved_pointer_space(self):
        # Two full frames fit at MTU 7648 only with a two-entry limit.
        self.assertEqual(tune.fitting_frames(7648, 15360, 2), 2)
        self.assertEqual(tune.fitting_frames(7648, 15360, 10), 1)
        self.assertEqual(tune.fitting_frames(1512, 15360, 40), 9)
        self.assertEqual(tune.fitting_frames(1500, 16385, 40), 10)
        self.assertEqual(tune.fitting_frames(1500, 15360, 1), 1)
        self.assertEqual(tune.fitting_frames(8178, 8225, 1), 0)
        self.assertEqual(tune.fitting_frames(8178, 8226, 1), 1)
        # No trailing alignment bytes needed after the last packet.
        self.assertEqual(tune.fitting_frames(1501, 3068, 2), 1)
        self.assertEqual(tune.fitting_frames(1501, 3069, 2), 2)

    def test_negotiated_frame_limits(self):
        # With the frame limit already fixed, each block starts with
        # that many reserved entries even at MTUs larger than the target.
        for limit in (15360, 16385, 61440):
            for frames in (1, 2, 4, 7, 10, 12, 40):
                for mtu in range(1280, 8179):
                    end = 12 + 8 + 4*(frames+1)
                    count = 0
                    while count < frames:
                        end = (end+3) & ~3
                        end += 2 + 14 + mtu
                        if end > limit:
                            break
                        count += 1
                    self.assertEqual(tune.fitting_frames(mtu, limit, frames), count, (mtu, limit, frames))

    def test_packet_rates(self):
        self.assertEqual(tune.timer_for(10, 200000, 300_000_000, 5), 5)
        self.assertEqual(tune.timer_for(20000, 150000, 0, 40), 400)
        self.assertEqual(tune.timer_for(0, 0, 0, 400), 5)
        for low, high, enter, stay in ((5, 10, 4000, 2000), (10, 15, 22000, 20000), (15, 40, 40000, 32000),
                                       (40, 80, 90000, 75000), (80, 400, 140000, 110000)):
            with self.subTest(timer=high):
                current = low
                for rate, expected in ((enter-1, low), (enter, high), (enter-1, high),
                                       (stay, high), (stay-1, low), (stay, low)):
                    current = tune.timer_for(rate, 0, 0, current)
                    self.assertEqual(current, expected)

    def test_packet_size_and_return_traffic(self):
        # A small-packet flow with substantial return traffic.
        rate = 24_000
        both = 36_000
        current = 5
        for size, expected in ((897, 10), (896, 15), (960, 15), (1024, 15), (1025, 10), (960, 10)):
            current = tune.timer_for(rate, both-rate, both*size, current)
            self.assertEqual(current, expected)
        # At the same rate a nearly one-way sender also benefits when
        # using full frames. Do not change on every seventh or eighth ACK.
        current = 5
        for rx, expected in ((750, 10), (749, 15), (750, 15), (1499, 15), (1500, 10), (800, 10)):
            current = tune.timer_for(rate, rx, 36_500_000, current)
            self.assertEqual(current, expected)
        self.assertEqual(tune.timer_for(12_000, 24_000, 6_000_000, 15), 10)
        self.assertEqual(tune.timer_for(rate, 40_000, 12_000_000, 15), 40)
        self.assertEqual(tune.timer_for(rate, 0, 170_000_000, 5), 80)

    def test_jumbo_and_asymmetric_rates(self):
        self.assertEqual(tune.timer_for(38_000, 2000, 300_000_000, 40), 400)
        self.assertEqual(tune.timer_for(12_000, 38_000, 300_000_000, 40), 400)
        self.assertEqual(tune.timer_for(18_000, 3000, 70_000_000, 0), 40)
        self.assertEqual(tune.timer_for(18_000, 3000, 137_500_000, 0), 80)
        self.assertEqual(tune.timer_for(18_000, 3000, 180_000_000, 40), 80)
        self.assertEqual(tune.timer_for(18_000, 3000, 180_000_000, 400), 400)

    def test_adaptive_cleanup(self):
        with tempfile.TemporaryFile() as timer, tempfile.TemporaryFile() as packets:
            timer.write(b"100")
            packets.write(b"0")
            timer.flush()
            packets.flush()
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "interrupted"):
                def stop():
                    self.assertEqual(tune.number(timer), 5)
                    raise RuntimeError("interrupted")

                tune.adapt(timer, packets, packets, packets, packets, stop)
            self.assertEqual(tune.number(timer), 100)

            def other_writer():
                tune.set_timer(timer, 200)
                return True

            with redirect_stdout(io.StringIO()):
                stats = tune.adapt(timer, packets, packets, packets, packets, other_writer)
            self.assertEqual(stats["restored_us"], 200)
            self.assertEqual(tune.number(timer), 200)

    def test_interrupted_helper(self):
        stream = io.StringIO("ready\n")
        status = json.dumps(dict(original_us=400, restored_us=400))
        helper = SimpleNamespace(stdout=stream, poll=lambda: 0, returncode=0, communicate=lambda timeout: (status, None))
        out = io.StringIO()
        with (patch("bench.child", return_value=nullcontext(helper)), redirect_stdout(out),
              patch("bench.select.select", return_value=([stream], [], [])),
              self.assertRaisesRegex(RuntimeError, "stopped during the test"), adaptive_timer("left", "usb0")):
            pass
        self.assertEqual(out.getvalue(), "")

    def test_interrupted_timer_change(self):
        store = tune.set_timer
        for observed, expected in ((5, 100), (400, 100), (200, 200)):
            with self.subTest(observed=observed), tempfile.TemporaryFile() as timer, tempfile.TemporaryFile() as counter:
                store(timer, 100)
                store(counter, 0)

                def interrupt(file, target, saved=observed):
                    if target == 400:
                        store(file, saved)
                        raise OSError("interrupted store")
                    store(file, target)

                with (patch.object(tune, "set_timer", interrupt), patch.object(tune, "timer_for", return_value=400),
                      self.assertRaisesRegex(OSError, "interrupted store")):
                    tune.adapt(timer, counter, counter, counter, counter, iter((False, True)).__next__)
                self.assertEqual(tune.number(timer), expected)

    def test_exclusive_timer(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "timer"
            path.write_text("400")
            with path.open("r+b") as owner, path.open("r+b") as other, tempfile.TemporaryFile() as counter:
                def stop():
                    with self.assertRaisesRegex(RuntimeError, "already running"):
                        tune.adapt(other, counter, counter, counter, counter, lambda: True)
                    self.assertEqual(tune.number(owner), 5)
                    return True

                counter.write(b"0")
                counter.flush()
                tune.adapt(owner, counter, counter, counter, counter, stop)
            self.assertEqual(path.read_text(), "400")

    def test_idle_to_bulk(self):
        # A jumbo upload can saturate the link well below 100k packets/s.
        with (
            tempfile.TemporaryFile() as timer,
            tempfile.TemporaryFile() as packets,
            tempfile.TemporaryFile() as traffic,
            tempfile.TemporaryFile() as zero,
        ):
            for file, value in ((timer, 400), (packets, 0), (traffic, 0), (zero, 0)):
                file.write(str(value).encode())
                file.flush()
            observed = []

            def sample():
                observed.append(tune.number(timer))
                if len(observed) == 1:
                    tune.set_timer(packets, 380)
                    tune.set_timer(traffic, 3_000_000)
                return len(observed) == 3

            with patch.object(tune.time, "monotonic", side_effect=[0, .01, .02]):
                result = tune.adapt(timer, packets, zero, traffic, zero, sample)
            self.assertEqual(observed, [5, 400, 5])
            self.assertEqual(result["changes"], 2)
            self.assertEqual(result["seconds_by_timer"], {5: .01, 400: .01})
            self.assertEqual(result["restored_us"], 400)

    def test_invalid_driver_values(self):
        for timer, threshold in ((-1, None), (4, None), (4294968, None), (None, -1), (None, 65536)):
            args = SimpleNamespace(driver="cdc_ncm", full_ntb=False, adaptive=False, bql_bytes=None,
                                   tx_timer_usecs=timer, min_tx_pkt=threshold)
            with self.assertRaisesRegex(RuntimeError, "expected"), tuning(args):
                self.fail("invalid driver value accepted")

    def test_queue_cap_cleanup(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            maximum = path / "limit_max"
            maximum.write_text("200000\n")
            (path / "limit_min").write_text("1000\n")
            for value in (0, 999, 200001):
                with self.assertRaisesRegex(RuntimeError, "queue limits"), queue_cap(path, value):
                    self.fail("out-of-range queue change")
            with self.assertRaisesRegex(RuntimeError, "interrupted"), queue_cap(path, 32768):
                self.assertEqual(maximum.read_text(), "32768")
                raise RuntimeError("interrupted")
            self.assertEqual(maximum.read_text(), "200000\n")

    def test_interrupted_driver_write(self):
        write = Path.write_text

        def interrupted(path, text):
            write(path, text)
            if text == "32768":
                raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            base = root / "usb0/cdc_ncm"
            base.mkdir(parents=True)
            (base / "limit_min").write_text("0")
            for key, default in (("limit_max", "200000"), ("tx_timer_usecs", "400"), ("min_tx_pkt", "12288")):
                attr = base / key
                attr.write_text(default)
                args = SimpleNamespace(driver="cdc_ncm", full_ntb=False, adaptive=False, bql_bytes=None,
                                       tx_timer_usecs=None, min_tx_pkt=None)
                setattr(args, key, 32768)
                change = queue_cap(base, 32768) if key == "limit_max" else tuning(args)
                with (self.subTest(key=key), patch("bench.netdev", return_value=("usb0",)),
                      patch("bench.Path", return_value=root), patch.object(Path, "write_text", interrupted),
                      self.assertRaises(KeyboardInterrupt), change):
                    self.fail("interrupted write returned")
                self.assertEqual(attr.read_text(), default)


class Reporting(unittest.TestCase):
    def test_guest_probe_size(self):
        for load in ("busy", "interactive", "window", "multi", "udp", "mixed", "bursts", "followups"):
            self.assertEqual(vm.reply_size(load, None), 4096 if load in ("busy", "interactive", "window") else 0)
            if load in ("followups", "bursts"):
                with self.assertRaisesRegex(SystemExit, "background transfer"):
                    vm.reply_size(load, "4096")
                continue
            for size in REPLIES:
                self.assertEqual(vm.reply_size(load, str(size)), size)
            for value in ("0", "-1", "5", "1024", "4096.1", "a"):
                with self.assertRaisesRegex(SystemExit, "TEST_REPLY_BYTES"):
                    vm.reply_size(load, value)

    def test_guest_pair(self):
        def boot(log):
            order = vm.os.environ["TEST_TUNING"]
            log.write_text(order)
            if interrupted and order == "reverse":
                raise SystemExit("test interrupted")

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "build").mkdir()
            for workload, reports in (("mixed", ["tuning", "requests"]), ("busy", ["tuning"]),
                                      ("bursts", ["requests"]), ("followups", ["requests"]), ("udp", [])):
                interrupted = not reports
                with (self.subTest(workload=workload), redirect_stdout(io.StringIO()),
                      patch.object(vm, "ROOT", root), patch.object(vm, "boot", side_effect=boot) as guest,
                      patch.object(vm.sp, "run") as run,
                      patch.dict(vm.os.environ, TEST_TUNING="both", TEST_LOAD=workload)):
                    if interrupted:
                        with self.assertRaisesRegex(SystemExit, "interrupted"):
                            vm.main()
                    else:
                        vm.main()
                    self.assertEqual(vm.os.environ["TEST_TUNING"], "both")
                    logs = [call.args[0] for call in guest.call_args_list]
                    self.assertEqual([log.read_text() for log in logs], ["default", "reverse"])
                    self.assertEqual([call.args[0][3] for call in run.call_args_list],
                                     ["--"+name for name in reports for _ in range(2)])
                    self.assertEqual(sorted(logs[0].parent.glob("*.csv")),
                                     sorted(logs[0].parent / (name+".csv") for name in reports))
            self.assertEqual(len(list((root / "build").iterdir())), 5)

    def test_scheduled_request_delay(self):
        # A 46 ms stall also delays the next two 20 ms slots. The
        # subsequent round trips themselves take only one millisecond.
        now = 0
        delays = iter((1, 1, 46, 1, 1, 1))  # includes the two warm-ups

        def wait(seconds):
            nonlocal now
            now += round(seconds*1e9)

        def respond(data):
            wait(next(delays)/1000)
            data[:] = peer.sendall.call_args.args[0]
            return len(data)

        out = io.StringIO()
        with (patch("check.socket.socket") as connection, patch("check.time.sleep", wait),
              patch("check.time.perf_counter_ns", lambda: now), redirect_stdout(out)):
            peer = connection.return_value.__enter__.return_value
            peer.recv_into.side_effect = respond
            transactions(False, "192.0.2.1", 4, probe=64)
        row = json.loads(out.getvalue())
        self.assertEqual(row["late"], 1)
        self.assertEqual(row["deadline_misses"], 2)
        self.assertEqual(row["ms"]["median"], 1)
        self.assertEqual(row["scheduled_ms"]["median"], 17.5)

    def test_loaded_requests(self):
        steps = list(exchanges(120, False, 4096))
        self.assertEqual(steps, [(i, 4096) for i in range(-2, 120)])
        sample = dict(probe_bytes=4096, probe_samples=120, probe_late=2,
                      probe_median_ms=.1, probe_p95_ms=.2, probe_p99_ms=.3)
        self.assertEqual(probe_results(dict(sample, direction="rev"), 4096, 3), sample)
        newer = dict(sample, probe_deadline_misses=3, probe_scheduled_p95_ms=.4, probe_scheduled_p99_ms=21)
        self.assertEqual(probe_results(newer, 4096, 3), newer)
        with self.assertRaisesRegex(RuntimeError, "missed deadlines"):
            probe_results(newer | {"probe_scheduled_p99_ms": 19}, 4096, 3)
        with self.assertRaisesRegex(RuntimeError, "missed deadlines"):
            probe_results(newer | {"probe_deadline_misses": 7}, 4096, 3)
        for key, wrong in (("probe_deadline_misses", 1), ("probe_deadline_misses", 121),
                           ("probe_scheduled_p95_ms", .1), ("probe_scheduled_p99_ms", .35)):
            with self.assertRaisesRegex(RuntimeError, "scheduled replies"):
                probe_results(newer | {key: wrong}, 4096, 3)
        newer.pop("probe_scheduled_p95_ms")
        with self.assertRaisesRegex(RuntimeError, "inconsistent TCP probes"):
            probe_results(newer, 4096, 3)
        self.assertEqual(probe_results({}, None, 3), {})
        with self.assertRaisesRegex(RuntimeError, "unexpected TCP probes"):
            probe_results(sample, None, 3)
        for key, wrong in (("probe_bytes", 64), ("probe_samples", 119), ("probe_late", 121),
                           ("probe_median_ms", .21), ("probe_p99_ms", float("inf"))):
            with self.subTest(field=key), self.assertRaisesRegex(RuntimeError, "inconsistent TCP probes"):
                probe_results(sample | {key: wrong}, 4096, 3)

    def test_queue_mtu(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "queue.log"

            def read_series(mtu, frames, count, **measurements):
                rows = [dict(kernel="test", mtu=mtu, frames=frames, timer=timer, iteration=i,
                             offered=count, received=count, missing=0, drops=0, held=29, **measurements)
                        for timer in (400, 40, 5) for i in range(12)]
                path.write_text("".join("QUEUE " + json.dumps(r) + "\n" for r in rows) + "GUEST TEST PASSED\n")
                return queue_trials(path)

            for mtu, frames, count in ((1512, 10, 512), (3750, 4, 256), (3812, 4, 256),
                                       (7500, 2, 128), (7648, 2, 128)):
                for cap in (frames, 12 if frames == 10 else 10):
                    self.assertEqual(len(read_series(mtu, cap, count)), 36)
                with self.assertRaisesRegex(RuntimeError, "frame count"):
                    read_series(mtu, frames, count-1)
            with self.assertRaisesRegex(RuntimeError, "profile"):
                read_series(7500, 4, 128)
            self.assertEqual(len(read_series(7648, 2, 128, max_packed=2)), 36)
            with self.assertRaisesRegex(RuntimeError, "impossible packet count"):
                read_series(7648, 10, 128, max_packed=2)

    def test_reply_after_download(self):
        order = list(followup_schedule(2))
        self.assertEqual(order, list(followup_schedule(2)))
        self.assertEqual(sorted(order), [(i, gap) for i in range(-2, 2) for gap in FOLLOWUP_MS])
        self.assertNotEqual([g for i, g in order if i == 0], [g for i, g in order if i == 1])

        class Peer:
            def __init__(self):
                self.request = None

            def sendall(self, data):
                self.request = data

            def recv_into(self, buffer):
                size = int.from_bytes(self.request[-4:], "big")
                buffer[:] = self.request * (size//64)
                return size

        size = DOWNLOADS[0]
        with patch("check.time.sleep") as wait:
            rows = list(followups(Peer(), False, 2, size))
        self.assertEqual([r["gap_ms"] for r in rows], list(FOLLOWUP_MS))
        self.assertEqual(wait.call_count, len(order)*2-4)  # No sleep for an immediate follow-up.
        for row in rows:
            self.assertEqual((row["download_bytes"], row["reply_bytes"]), (size, 4096))
            for name in ("download_ms", "elapsed_gap_ms", "ms", "combined_ms"):
                self.assertEqual(row[name]["n"], 2)

        # The slow file and slow reply occur in different transactions.
        # Neither the deliberate pause nor the scheduler overshoot counts.
        def clock():
            for j, (i, gap) in enumerate(order):
                duration = 1 if i == 0 else 4
                for t in (0, duration, duration+gap+2, 5+gap+2):
                    yield (j*100+t)*1_000_000

        with patch("check.time.sleep"), patch("check.time.perf_counter_ns", side_effect=clock()):
            rows = list(followups(Peer(), False, 2, size))
        for row in rows:
            self.assertEqual(row["download_ms"]["p95"], 4)
            self.assertEqual(row["ms"]["p95"], 4)
            self.assertEqual(row["elapsed_gap_ms"]["median"], row["gap_ms"]+2)
            self.assertEqual(row["combined_ms"]["p95"], 5)

        class Broken(Peer):
            def recv_into(self, buffer):
                n = super().recv_into(buffer)
                if n == 4096:
                    buffer[-1] ^= 1
                return n

        with patch("check.time.sleep"), self.assertRaisesRegex(RuntimeError, "wrong download or follow-up"):
            list(followups(Broken(), False, 2, size))

    def test_request_schedule(self):
        requests = list(exchanges(100, False))
        self.assertEqual(len(requests), 108*len(REPLIES))
        self.assertEqual([size for i, size in requests if i == 0], list(REPLIES))
        bursts = list(exchanges(20, True))
        self.assertEqual(len(bursts), 22*len(BURSTS))
        self.assertEqual([size for i, size in bursts if i == 1], list(reversed(BURSTS)))
        self.assertEqual([size for i, size in bursts if i == 2], list(BURSTS))
        rows = [dict(kernel="test", frames=10, ntb=15360, mtu=1500, adaptive=adaptive,
                     reply_bytes=size, gap_ms=GAP_MS, n=20, lost=0, median=.2, p95=.3, p99=.4, max=.4)
                for adaptive in (False, True) for size in BURSTS]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "guest.log"

            def read_series():
                lines = ["GUEST REQUEST " + json.dumps(r) for r in rows]
                path.write_text("\n".join(lines + ["GUEST TEST PASSED"]))
                return list(request_trials(path))

            self.assertEqual(sum(r["n"] for r in read_series()), 240)
            rows[-1]["n"] = 19
            with self.assertRaisesRegex(RuntimeError, "inconsistent"):
                read_series()
            rows[-1]["gap_ms"] = 0
            with self.assertRaisesRegex(RuntimeError, "mixed"):
                read_series()
            rows = [dict(kernel="test", frames=10, ntb=15360, mtu=1500, adaptive=adaptive,
                         reply_bytes=4096, gap_ms=gap, n=20, lost=0, median=.2, p95=.3, p99=.4, max=.4,
                         download_bytes=4194304, download_median_ms=20, download_p95_ms=25, elapsed_gap_ms=gap+.01)
                    for adaptive in (True, False) for gap in FOLLOWUP_MS]
            self.assertEqual(sum(r["n"] for r in read_series()), 280)
            for row in rows:
                row.update(combined_median_ms=20.2, combined_p95_ms=25.15)
            self.assertEqual(read_series()[0]["combined_p95_ms"], 25.15)
            # A larger block can have the same frame limit and MTU.
            display = io.StringIO()
            with redirect_stdout(display):
                request_summary([rows[0], dict(rows[0], ntb=30720)])
            self.assertEqual([line.split()[3] for line in display.getvalue().splitlines()[1:]], ["15360", "30720"])
            self.assertIn("25.150", display.getvalue())
            for key, wrong, message in (("download_bytes", 262144, "mixed"), ("download_p95_ms", 19, "timing"),
                                        ("combined_median_ms", 19, "combined"), ("combined_p95_ms", 24, "combined"),
                                        ("elapsed_gap_ms", 19.9, "timing"), ("gap_ms", 3, "order"),
                                        ("reply_bytes", 64, "order")):
                old = rows[-1][key]
                rows[-1][key] = wrong
                with self.subTest(field=key), self.assertRaisesRegex(RuntimeError, message):
                    read_series()
                rows[-1][key] = old

    def test_schedule(self):
        opts = dict(repeat=2, directions=["fwd", "rev", "both"])
        self.assertEqual([row[0] for row in workloads(opts)], ["fwd", "rev", "both", "rev", "both", "fwd"])
        series = list(workloads(dict(repeat=2, mixed=True)))
        self.assertEqual(len(series), 16)
        self.assertEqual(series[:8], series[8:][::-1])
        self.assertEqual(series[1], ("fwd", 250, 25))
        self.assertEqual(series[4], ("rev", None, 250))
        self.assertEqual(series[7], ("both", None, None))

    def timer_helper(self, active):
        @contextmanager
        def timer(name, iface):
            active.add(iface)
            try:
                yield
            finally:
                active.remove(iface)
                emit("adaptive", namespace=name, iface=iface, original_us=400, restored_us=400,
                     changes=4, samples=320, cpu_seconds=.012, seconds_by_timer={5: .4, 80: 1.6})

        return patch("bench.adaptive_timer", timer)

    def test_paired_requests(self):
        opts = SimpleNamespace(driver="cdc_ncm", compare_adaptive=True, adaptive=False, mtu=1500,
                               repeat=2, requests=20, bursts=5, followups=7, download_kib=256, mib=4, self_test=False)
        ifaces = ["usb0", "usb1"]
        active = set()

        def replies(src, dst, ip, count, burst, download):
            self.assertIn(active, (set(), set(ifaces)))
            self.assertEqual((src, dst), ("right", "left") if ":" in ip else ("left", "right"))

            def sample(value):
                return dict(n=count, lost=0, mean=value, median=value, p95=value, p99=value, max=value)

            stats = sample(.25 if active else 1)
            if download:
                for gap in FOLLOWUP_MS:
                    yield dict(host=ip, gap_ms=gap, reply_bytes=4096, download_bytes=download, ms=stats,
                               download_ms=sample(4 if active else 3), elapsed_gap_ms=sample(gap+.05),
                               combined_ms=sample(4.25 if active else 4))
            else:
                for size in BURSTS if burst else REPLIES:
                    yield dict(host=ip, gap_ms=GAP_MS if burst else 0, reply_bytes=size, ms=stats)

        out = io.StringIO()
        with (redirect_stdout(out), self.timer_helper(active), patch("check.request_test", replies),
              patch("check.test_link", return_value=nullcontext((["left", "right"], ifaces))),
              patch("check.traffic") as verify):
            for iface in ifaces:
                emit("profile", port=iface, values=dict(tx_timer_usecs="400", tx_max="15360", wNtbOutMaxDatagrams="10"))
            check(opts)
        verify.assert_called_once_with(["left", "right"], ifaces, 1500, 4*1024*1024)
        self.assertFalse(active)
        events = [json.loads(line) for line in out.getvalue().splitlines()]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "short.jsonl"

            def read_series():
                path.write_text("".join(json.dumps(obj)+"\n" for obj in events))
                return list(check_trials(path))

            rows = read_series()
            self.assertEqual(len(rows), 64)
            helpers = list(timer_trials(path, check_trials))
            self.assertEqual(len(helpers), 4)
            self.assertEqual({r["namespace"] for r in helpers}, {"left", "right"})
            self.assertTrue(all(r["p95_change_pct"] == -75 for r in rows))
            self.assertEqual([r["request_direction"] for r in rows[::16]], ["fwd", "rev", "rev", "fwd"])
            self.assertEqual(sum(r.get("adaptive_file_median_ms") == 4 for r in rows), 28)
            self.assertEqual(sum(r.get("adaptive_combined_p95_ms") == 4.25 for r in rows), 28)
            display = io.StringIO()
            with redirect_stdout(display):
                check_summary(rows)
            self.assertEqual(display.getvalue().count("-75.0"), 32)
            self.assertIn("4.250", display.getvalue())
            with self.assertRaisesRegex(RuntimeError, "duplicate paired"):
                check_summary(rows+rows)
            # The USB/IP guest can reuse the same name after moving each
            # adapter. Two records for one side must never pass as a pair.
            fixture = next(e for e in events if e["kind"] == "fixture")
            fixture["ifaces"] = ["usb0", "usb0"]
            workers = [e for e in events if e["kind"] == "adaptive"]
            for worker in workers:
                worker["iface"] = "usb0"
            self.assertEqual(len(read_series()), 64)
            other = workers[0]["namespace"]
            workers[0]["namespace"] = workers[1]["namespace"]
            with self.assertRaisesRegex(RuntimeError, "test namespaces"):
                read_series()
            workers[0]["namespace"] = other
            request = next(e for e in events if e.get("download_bytes"))
            request["host"] = "fd27:1::1"
            with self.assertRaisesRegex(RuntimeError, "misordered request"):
                read_series()
            request["host"] = "192.0.2.2"
            request["download_ms"]["n"] -= 1
            with self.assertRaisesRegex(RuntimeError, "download samples"):
                read_series()
            request["download_ms"]["n"] += 1
            combined = request["combined_ms"]
            combined["mean"] -= .1
            with self.assertRaisesRegex(RuntimeError, "combined time"):
                read_series()
            combined["mean"] += .1
            del request["combined_ms"]
            with self.assertRaisesRegex(RuntimeError, "paired request"):
                read_series()
            for e in events:
                e.pop("combined_ms", None)
            self.assertEqual(len(read_series()), 64)  # Existing recordings.
            events.pop()
            with self.assertRaisesRegex(RuntimeError, "payload verification"):
                read_series()

    def test_timer_accounting(self):
        worker = dict(iface="usb0", original_us=400, restored_us=400, changes=2, seconds_by_timer={"5": 3, "40": 1})
        path = Path("series.log")
        old = timer_cost(path, 1, worker)
        self.assertIsNone(old["cpu_pct"])
        self.assertEqual(old["changes_per_s"], .5)
        self.assertEqual(old["seconds_at_5us"], 3)
        for bad in (dict(seconds_by_timer={}), dict(cpu_seconds=-1, samples=3), dict(samples=3),
                    dict(cpu_seconds=.001, samples=1), dict(restored_us=5), dict(seconds_by_timer={"5": -2})):
            with self.assertRaises(RuntimeError):
                timer_cost(path, 1, worker | bad)

    def test_paired_timer_run(self):
        opts = SimpleNamespace(driver="cdc_ncm", compare_adaptive=True, adaptive=False, mtu=1500,
                               repeat=2, directions=["fwd", "rev"], streams=1, seconds=2, ping_ms=10)
        ifaces = ["usb0", "usb1"]
        active = set()
        rtt = dict(mean=.1, median=.1, p95=.2, p99=.25, max=.3, lost=0)

        def counter(value):
            stats = dict(bytes=value*100000, packets=value*100, errors=0, dropped=0)
            return dict(net=dict(rx=stats, tx=stats), driver={k: value*10 for k in NCM_COUNTERS.values()})

        def transfer(names, devices, dst, direction, args):
            self.assertIn(active, (set(), set(ifaces)))
            count = 200000 if active else 100000
            return dict(direction=direction, gbps=count*4e-9, rtt=dict(rtt, n=160),
                        summary=dict(sum_received=dict(seconds=2, bytes=count)),
                        busy_cores=.2, retrans=0, before=[counter(0)]*2, after=[counter(1)]*2,
                        intervals=[dict(sum=dict(seconds=1))]*3)

        out = io.StringIO()
        with (redirect_stdout(out), self.timer_helper(active), patch("bench.trial", transfer),
              patch("bench.ping_samples", return_value=dict(rtt, n=100))):
            for iface in ifaces:
                emit("profile", port=iface, values=dict(tx_timer_usecs="400"))
            emit("fixture", args=vars(opts), namespaces=["left", "right"], ifaces=ifaces)
            measure(["left", "right"], ifaces, "192.0.2.2", opts)
        events = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertFalse(active)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "paired.jsonl"

            def read_series():
                path.write_text("".join(json.dumps(obj)+"\n" for obj in events))
                return list(trials(path))

            rows = read_series()
            self.assertEqual([r["pair"] for r in rows], [1]*4+[2]*4)
            helpers = list(timer_trials(path, trials))
            self.assertEqual([r["phase"] for r in helpers], [1, 1, 2, 2])
            self.assertTrue(all(r["cpu_pct"] == .6 and r["samples_per_s"] == 160 for r in helpers))
            display = io.StringIO()
            with redirect_stdout(display):
                timer_summary(helpers)
            self.assertEqual(display.getvalue().count("80us=1.6"), 4)
            self.assertEqual([r["received_bytes"] for r in rows], [100000]*2+[200000]*4+[100000]*2)
            self.assertEqual([r["timer_us"] for r in rows], ["400"]*2+["adaptive"]*4+["400"]*2)
            self.assertEqual([r["direction"] for r in rows], ["fwd", "rev"]*2+["rev", "fwd"]*2)
            display = io.StringIO()
            with redirect_stdout(display):
                summary(rows)
            self.assertIn("paired 400us", display.getvalue())
            self.assertIn("paired adaptive", display.getvalue())
            self.assertEqual(display.getvalue().count("+100.0"), 2)
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "duplicate paired"):
                summary(rows + rows)
            restore = [e for e in events if e["kind"] == "adaptive"][-1]
            restore["restored_us"] = 5
            with self.assertRaisesRegex(RuntimeError, "incomplete adaptive"):
                read_series()
            restore["restored_us"] = 400
            events.pop()
            with self.assertRaisesRegex(RuntimeError, "incomplete or misordered run"):
                read_series()
            del events[-3:]
            with self.assertRaisesRegex(RuntimeError, "timer comparison"):
                read_series()

    def test_paired_change_per_direction(self):
        # A faster upload can hide a slower download in the total.
        rows = []
        for pair, base, gain in ((1, 1, .2), (2, 4, .4)):
            for mode in ("400", "adaptive"):
                delta = gain if mode == "adaptive" else 0
                rows.append(dict(series="load", ip_version=4, protocol="tcp", pair=pair, trial=1,
                                 timer_us=mode, streams=1, tcp_mbps=None, return_mbps=None, direction="both",
                                 fwd_gbps=base+delta, rev_gbps=base-delta, gbps=base*2, retransmits=0,
                                 idle_ms=.3, p95_ms=.8-delta, p99_ms=1+delta, return_retransmits=None,
                                 probe_bytes=4096, probe_p95_ms=1-delta, probe_p99_ms=2-delta))
        display = io.StringIO()
        with redirect_stdout(display):
            summary(rows)
        line = display.getvalue().splitlines()[-1].split()
        self.assertEqual(line[-8:], ["+0.0", "+15.0/-15.0", "-", "-0.300", "+0.300", "-0.300", "-0.300", "-/-"])

    def test_udp_schedule(self):
        self.assertEqual(udp_rate(25, 1, 1), "25000000")
        self.assertEqual(udp_rate(25, 4, 24), "6250000/24")
        for size in (0, 1001):
            with self.assertRaisesRegex(RuntimeError, "burst size"):
                udp_rate(25, 4, size)
        opts = dict(repeat=2, datagrams=True, mtu=1500)
        self.assertEqual(tuple(workloads(opts)), DATAGRAMS + DATAGRAMS[::-1])
        ipv6 = list(workloads(dict(opts, ipv6=True)))
        self.assertEqual(ipv6[0], ("fwd", 25, 128))
        self.assertEqual(ipv6[5], ("fwd", 1800, 1452))
        self.assertEqual(ipv6[:8], ipv6[8:][::-1])
        self.assertEqual(max(n for _, _, n in workloads(dict(opts, mtu=1280))), 1252)

    def test_udp_host_counters(self):
        v4 = """Ip: InReceives FragCreates
Ip: 123 1
Icmp: InMsgs
Icmp: 100
Udp: InErrors RcvbufErrors SndbufErrors InCsumErrors
Udp: 6 4 3 2"""
        v6 = """Ip6FragCreates 1
Icmp6InMsgs 100
Udp6InErrors 6
Udp6RcvbufErrors 4
Udp6SndbufErrors 3
Udp6InCsumErrors 2"""
        expected = dict(ip_fragments=1, udp_in_errors=6, udp_rcvbuf_errors=4,
                        udp_sndbuf_errors=3, udp_checksum_errors=2)
        self.assertEqual(udp_stats(v4, False), expected)
        self.assertEqual(udp_stats(v6, True), expected)

    def test_socket_buffers(self):
        sizes = dict(sock_bufsize=1048576, sndbuf_actual=2097152, rcvbuf_actual=2097152)
        self.assertEqual(socket_sizes(sizes, 1048576, "udp"), dict(
            udp_buffer_bytes=1048576, udp_client_sndbuf=2097152, udp_client_rcvbuf=2097152))
        with self.assertRaisesRegex(RuntimeError, "requested buffer"):
            socket_sizes(sizes, 0, "tcp")
        with self.assertRaisesRegex(RuntimeError, "requested buffer"):
            socket_sizes(dict(sizes, rcvbuf_actual=212992), 1048576, "udp")

    def test_asymmetric_counters(self):
        def link(n):
            stats = dict(bytes=1514*n, packets=n, errors=0, dropped=0)
            return dict(net=dict(rx=stats, tx=stats), driver={k: n//10 for k in NCM_COUNTERS.values()})

        before = [link(80), link(10)]
        after = [link(1080), link(40)]
        after[1]["driver"]["tx_ntbs"] += 12
        out = link_counters(before, after, ncm=True)
        self.assertEqual(out["tx_ntbs"], 115)
        self.assertEqual((out["fwd_tx_ntbs"], out["rev_tx_ntbs"]), (100, 15))
        self.assertEqual((out["fwd_tx_frames"], out["rev_tx_frames"]), (1000, 30))
        after[1]["driver"]["tx_ntbs"] = 0  # Masked by the forward increase if added first.
        with self.assertRaisesRegex(RuntimeError, "rev tx_ntbs counter reset"):
            link_counters(before, after, ncm=True)
        after[1]["driver"].pop("tx_ntbs")
        with self.assertRaisesRegex(RuntimeError, "missing NCM counter"):
            link_counters(before, after, ncm=True)
        self.assertNotIn("tx_ntbs", link_counters(before, after, ncm=False))

    def test_queue_drops(self):
        before = [dict(qdisc_drops=6), dict(qdisc_drops=30)]
        after = [dict(qdisc_drops=7), dict(qdisc_drops=33)]
        self.assertEqual(queue_drops(before, after), 4)
        self.assertIsNone(queue_drops([{}, {}], [{}, {}]))
        with self.assertRaisesRegex(RuntimeError, "missing"):
            queue_drops(before, [after[0], {}])
        with self.assertRaisesRegex(RuntimeError, "reset"):
            queue_drops(before, [dict(qdisc_drops=5), after[1]])

    def test_guest_comparison(self):
        cases = [("fwd", 50, 5), ("fwd", 250, 25), ("fwd", 1000, 100),
                 ("fwd", None, 250), ("rev", None, 250),
                 ("fwd", None, None), ("rev", None, None), ("both", None, None)]
        for first in (False, True):
            logs = []
            for adaptive in (first, not first):
                settings = dict(kernel="test", frames=10, ntb=15360, mtu=1500, adaptive=adaptive)
                for size in (64, 4096, 65536):
                    logs.append("GUEST REQUEST " + json.dumps(dict(
                        **settings, reply_bytes=size, n=100, lost=0, median=.2, p95=.3, p99=.5, max=.9)))
                for direction, rate, back in cases:
                    logs.append("GUEST MIX " + json.dumps(dict(
                        **settings, direction=direction, target=rate, return_target=back,
                        mbps=rate or 2000, return_mbps=back, samples=240, lost=0,
                        retransmits=0, tx_drops=0, idle_ms=.3, median_ms=.4, p95_ms=.5, p99_ms=.8)))
            with tempfile.TemporaryDirectory() as work:
                path = Path(work) / "guest.log"
                path.write_text("\n".join(logs))
                with self.assertRaisesRegex(RuntimeError, "incomplete VM"):
                    list(tuning_trials(path))
                logs.append("GUEST TEST PASSED")
                path.write_text("\n".join(logs))
                rows = list(tuning_trials(path))
                self.assertEqual(len(rows), 16)
                self.assertEqual(len(list(request_trials(path))), 6)
                output = io.StringIO()
                with redirect_stdout(output):
                    tuning_summary(rows)
                lines = [line.split() for line in output.getvalue().splitlines()[1:]]
                self.assertEqual([line[1] for line in lines], ["default", "adaptive"]*8)
                self.assertEqual([line[2:8] for line in lines[::2]], [line[2:8] for line in lines[1::2]])
                output = io.StringIO()
                with redirect_stdout(output):
                    tuning_summary(rows + [dict(r, cpu_workers=2) for r in rows])
                self.assertEqual(len(output.getvalue().splitlines()), 33)
                self.assertEqual(output.getvalue().count("+CPU"), 16)
                probe = dict(probe_bytes=4096, probe_samples=120, probe_late=0,
                             probe_median_ms=.1, probe_p95_ms=.2, probe_p99_ms=.3)
                output = io.StringIO()
                with redirect_stdout(output):
                    tuning_summary(rows + [r | probe for r in rows])
                self.assertEqual(len(output.getvalue().splitlines()), 33)
                self.assertEqual(output.getvalue().count("+4096B"), 16)
                original = logs[3]
                first_load = json.loads(original.removeprefix("GUEST MIX "))
                first_load.update(tx_bytes=9984, tx_overhead=256)
                logs[3] = "GUEST MIX " + json.dumps(first_load)
                path.write_text("\n".join(logs))
                self.assertEqual(next(tuning_trials(path))["framing_pct"], 2.5)
                logs[3] = "GUEST MIX " + json.dumps(dict(first_load, tx_overhead=-1))
                path.write_text("\n".join(logs))
                with self.assertRaisesRegex(RuntimeError, "NCM byte counters"):
                    list(tuning_trials(path))
                for key in ("tx_frames", "tx_bytes", "tx_drops", *NCM_COUNTERS):
                    first_load.update({key: 10, "fwd_"+key: 8, "rev_"+key: 2})
                logs[3] = "GUEST MIX " + json.dumps(first_load)
                path.write_text("\n".join(logs))
                self.assertEqual(next(tuning_trials(path))["rev_tx_ntbs"], 2)
                logs[3] = "GUEST MIX " + json.dumps(dict(first_load, fwd_tx_frames=11))
                path.write_text("\n".join(logs))
                with self.assertRaisesRegex(RuntimeError, "per-direction tx_frames"):
                    list(tuning_trials(path))
                logs[3] = original
                logs[1] = logs[0]
                logs[-2] = logs[-3]
                path.write_text("\n".join(logs))
                with self.assertRaisesRegex(RuntimeError, "unmatched"):
                    list(tuning_trials(path))
                with self.assertRaisesRegex(RuntimeError, "order"):
                    list(request_trials(path))

    def test_ping_tail(self):
        report = "\n".join(f"time={i} ms" for i in range(100, 0, -1)) + "\n101 packets transmitted"
        rtt = latency(report)
        self.assertEqual((rtt["n"], rtt["lost"], rtt["median"], rtt["p95"], rtt["p99"], rtt["max"]),
                         (100, 1, 50.5, 95, 99, 100))
        check_pings(rtt, 101)
        with self.assertRaisesRegex(RuntimeError, "ping samples"):
            check_pings(rtt, 100)
        with self.assertRaisesRegex(RuntimeError, "ping samples"):
            check_pings(dict(rtt, p99=94), 101)
        with self.assertRaises(RuntimeError):
            # A duplicate could otherwise mask a missed request.
            latency("time=1 ms\ntime=2 ms (DUP!)\n2 packets transmitted")

    def test_one_frame_has_no_timer_comparison(self):
        settings = dict(kernel="test", frames=1, ntb=15360, mtu=7500, adaptive=False)
        requests = [dict(settings, reply_bytes=size, n=100, lost=0, median=.2, p95=.3, p99=.5, max=.9)
                    for size in REPLIES]
        loads = [dict(settings, direction=d, target=rate, return_target=back, return_mbps=back,
                      mbps=rate or 1000, samples=240, lost=0, retransmits=0, tx_drops=0,
                      idle_ms=.3, median_ms=.4, p95_ms=.5, p99_ms=.8)
                 for d, rate, back in workloads(dict(mixed=True, repeat=1))]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "one.log"

            def save():
                lines = ["GUEST REQUEST " + json.dumps(r) for r in requests]
                lines.extend("GUEST MIX " + json.dumps(r) for r in loads)
                path.write_text("\n".join(lines + ["GUEST TEST PASSED"]))

            save()
            self.assertEqual(len(list(request_trials(path))), 3)
            output = io.StringIO()
            with redirect_stdout(output):
                tuning_summary(list(tuning_trials(path)))
            self.assertEqual(output.getvalue().count("default"), 8)
            self.assertNotIn("adaptive", output.getvalue())
            loads[0]["adaptive"] = requests[0]["adaptive"] = True
            save()
            with self.assertRaisesRegex(RuntimeError, "order"):
                list(tuning_trials(path))
            with self.assertRaisesRegex(RuntimeError, "order"):
                list(request_trials(path))

    def test_window_comparison(self):
        sizes = [0, 262144]
        rows = [dict(kernel="test", frames=10, ntb=15360, mtu=1500, adaptive=True, comparison="window",
                     tcp_buffer_bytes=n, tcp_client_sndbuf=2*n or 16384, tcp_client_rcvbuf=2*n or 131072,
                     direction=d, target=rate, return_target=back, return_mbps=back,
                     mbps=rate or 1000, samples=240, lost=0, retransmits=0, tx_drops=0, qdisc_drops=0,
                     idle_ms=.3, median_ms=.4, p95_ms=.5, p99_ms=.8, probe_bytes=4096,
                     probe_samples=120, probe_late=0, probe_median_ms=.1, probe_p95_ms=.2, probe_p99_ms=.3)
                for n in sizes for d, rate, back in workloads(dict(mixed=True, repeat=1))]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "window.log"

            def read_series():
                lines = ["GUEST MIX " + json.dumps(r) for r in rows] + ["GUEST TEST PASSED"]
                path.write_text("\n".join(lines))
                return list(tuning_trials(path))

            for _ in range(2):
                output = io.StringIO()
                with redirect_stdout(output):
                    tuning_summary(read_series())
                self.assertEqual(output.getvalue().count("+buf0"), 8)
                self.assertEqual(output.getvalue().count("+buf262144"), 8)
                rows[:] = rows[8:] + rows[:8]
            for size in REPLIES:
                for row in rows:
                    row["probe_bytes"] = size
                self.assertEqual(len(read_series()), 16)
            rows[-1]["probe_bytes"] = 64
            with self.assertRaisesRegex(RuntimeError, "mixed"):
                read_series()
            rows[-1]["probe_bytes"] = rows[0]["probe_bytes"]
            old = rows[0].pop("tcp_client_rcvbuf")
            with self.assertRaisesRegex(RuntimeError, "TCP buffer"):
                read_series()
            rows[0]["tcp_client_rcvbuf"] = old
            rows[-1]["tcp_client_sndbuf"] = 1
            with self.assertRaisesRegex(RuntimeError, "TCP buffer"):
                read_series()
            rows[-1]["tcp_buffer_bytes"] = 0
            with self.assertRaisesRegex(RuntimeError, "unmatched"):
                read_series()

    def test_guest_datagrams(self):
        rows = [dict(kernel="test", frames=10, ntb=15360, mtu=1500, adaptive=adaptive,
                     direction=direction, streams=1, ip_version=4, target=rate, return_target=None,
                     mbps=rate*.99, return_mbps=None, fwd_mbps=rate*.99 if direction == "fwd" else None,
                     rev_mbps=rate*.99 if direction == "rev" else None, samples=239, lost=1, median_ms=.4, p95_ms=.5,
                     p99_ms=.8, retransmits=None, tx_drops=0, rx_drops=0, errors=0,
                     udp_length=size, udp_packets=100, udp_lost=1, udp_jitter_ms=.002)
                for adaptive in (True, False) for direction, rate, size in DATAGRAMS]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "guest.log"

            def read_series():
                path.write_text("".join("GUEST MIX " + json.dumps(r) + "\n" for r in rows) + "GUEST TEST PASSED\n")
                return list(tuning_trials(path))

            self.assertEqual(sum(r["udp_lost"] for r in read_series()), 16)
            for row in rows:
                # The driver can count a timeout after the block already left.
                row.update(tx_ntbs=100, tx_frames=675, tx_timeouts=101, tx_byte_limit=0, busy_cores=.81,
                           idle_ms=.3)
            with redirect_stdout(io.StringIO()) as table:
                tuning_summary(read_series())
            self.assertIn("frm/NTB", table.getvalue())
            self.assertEqual(table.getvalue().count("0.81    6.75"), 16)
            rows[-1]["udp_burst"] = 8
            with self.assertRaisesRegex(RuntimeError, "mixed"):
                read_series()
            for row in rows:
                row["udp_burst"] = 8
            groups = read_series()
            with redirect_stdout(io.StringIO()) as table:
                tuning_summary(groups + [dict(r, udp_burst=1) for r in groups])
            self.assertEqual(table.getvalue().count("+burst8"), 16)
            self.assertEqual(len(table.getvalue().splitlines()), 33)
            for row in rows:
                row.update(return_target=8, return_mbps=7.99, retransmits=0)
            self.assertTrue(all(r["return_mbps"] == 7.99 for r in read_series()))
            rows[-1]["retransmits"] = None
            with self.assertRaisesRegex(RuntimeError, "TCP return flow"):
                read_series()
            rows[-1]["return_target"] = 12
            with self.assertRaisesRegex(RuntimeError, "return rates"):
                read_series()
            for row in rows:
                row.update(return_target=None, return_mbps=None, retransmits=None)
            rows[-1]["tx_ntbs"] = 0
            with self.assertRaisesRegex(RuntimeError, "NCM counters"):
                read_series()
            rows[-1]["tx_ntbs"] = 100
            rows[-1]["udp_jitter_ms"] = -1
            with self.assertRaisesRegex(RuntimeError, "invalid UDP"):
                read_series()
            rows[-1]["udp_jitter_ms"] = 0
            rows[-1]["udp_rcvbuf_errors"] = -1
            with self.assertRaisesRegex(RuntimeError, "invalid UDP"):
                read_series()
            rows[-1]["udp_rcvbuf_errors"] = 0
            rows[-1]["fwd_mbps"] = 1
            with self.assertRaisesRegex(RuntimeError, "directional"):
                read_series()
            rows[-1]["fwd_mbps"] = None
            rows[-1]["udp_lost"] = 101
            with self.assertRaisesRegex(RuntimeError, "invalid UDP"):
                read_series()
            rows[-1]["udp_lost"] = 0
            rows[-1]["udp_length"] = 100
            with self.assertRaisesRegex(RuntimeError, "unmatched"):
                read_series()
            rows[-1]["ip_version"] = 6
            with self.assertRaisesRegex(RuntimeError, "mixed"):
                read_series()

    def test_paced_return(self):
        opt = dict(seconds=5, return_mbps=200)
        config = dict(protocol="TCP", num_streams=1, reverse=1, bidir=0, target_bitrate=200_000_000)
        rx = dict(seconds=6, bytes=149_250_000)
        other = dict(start=dict(test_start=config), end=dict(sum_received=rx, sum_sent=dict(retransmits=3)))
        result = dict(direction="fwd", background=other)
        self.assertEqual(return_traffic(result, opt), dict(return_mbps=200, return_rx_mbps=199,
                                                           return_retransmits=3))
        self.assertEqual(return_traffic(result, dict(opt, udp_mbps=25)), return_traffic(result, opt))
        config["protocol"] = "UDP"
        with self.assertRaisesRegex(RuntimeError, "incorrect"):
            return_traffic(result, dict(opt, udp_mbps=25))
        config["protocol"] = "TCP"
        with self.assertRaisesRegex(RuntimeError, "missing"):
            return_traffic(dict(direction="fwd"), opt)
        result["direction"] = "rev"
        with self.assertRaisesRegex(RuntimeError, "incorrect"):
            return_traffic(result, opt)
        config["reverse"] = 0
        self.assertEqual(return_traffic(result, opt)["return_rx_mbps"], 199)
        rx["seconds"] = 5
        with self.assertRaisesRegex(RuntimeError, "window"):
            return_traffic(result, opt)

    def test_parallel_streams(self):
        sizes = [(False, 250000), (True, 625000), (True, 0), (False, 125000)]
        streams = [dict(receiver=dict(sender=d, bytes=n)) for d, n in sizes]
        rx = dict(fwd=dict(bytes=625000), rev=dict(bytes=375000))
        rates = stream_rates(dict(streams=streams), rx, 5, 2)
        self.assertEqual(rates, dict(fwd_slowest_mbps=0, fwd_fastest_mbps=1,
                                     rev_slowest_mbps=.2, rev_fastest_mbps=.4))
        with self.assertRaisesRegex(RuntimeError, "missing TCP stream"):
            stream_rates(dict(streams=streams[1:]), rx, 5, 2)
        streams[0]["receiver"]["sender"] = True
        with self.assertRaisesRegex(RuntimeError, "per-stream"):
            stream_rates(dict(streams=streams), rx, 5, 2)

    def test_duplex_window(self):
        opts = dict(driver="veth", seconds=5, mtu=1500, streams=1, repeat=1, ping_ms=10,
                    directions=["both"], udp_mbps=200, udp_length=1448)
        rtt = dict(n=400, mean=.1, median=.1, p95=.2, p99=.25, max=.3, lost=0)

        def counters(value):
            c = dict(bytes=value, dropped=0, errors=0)
            return dict(net=dict(rx=c, tx=c), driver={})

        fwd = dict(seconds=5.0, bytes=125_000_000, packets=90000, lost_packets=7, sender=False, jitter_ms=.01)
        rev = dict(seconds=5.0, bytes=100_000_000, packets=80000, lost_packets=10, sender=False, jitter_ms=.02)
        data = [dict(kind="fixture", args=opts), dict(kind="idle", rtt=dict(rtt, n=100)),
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
            self.assertEqual((row["udp_fwd_jitter_ms"], row["udp_rev_jitter_ms"]), (.01, .02))
            self.assertEqual((row["udp_fwd_lost_packets"], row["udp_rev_lost_packets"]), (7, 10))
            fwd["lost_packets"] = -1
            with self.assertRaisesRegex(RuntimeError, "UDP receiver"):
                read_trial()
            fwd["lost_packets"] = 7
            self.assertIsNone(row["retransmits"])
            output = io.StringIO()
            with redirect_stdout(output):
                summary([row, dict(row, ip_version=6, streams=4, udp_length=128, udp_rcvbuf_errors=23)])
            header, v4, v6 = output.getvalue().splitlines()
            self.assertIn("ping_lost", header)
            self.assertIn("duplex_fwd/rev", header)
            self.assertIn("RX_buf", header)
            self.assertIn("0.200/0.160", v4)
            self.assertIn("UDP 200 1448B", v4)
            self.assertIn("IPv6 4x UDP 200 128B", v6)
            self.assertEqual([line.split()[-2:] for line in (v4, v6)], [["17", "-"], ["17", "23"]])
            rtt["n"] = 399
            with self.assertRaisesRegex(RuntimeError, "ping samples"):
                read_trial()
            rtt["lost"] = 1
            self.assertEqual(read_trial()["lost_pings"], 1)
            for value in (5.2, 4.8):
                rev["seconds"] = value
                with self.assertRaisesRegex(RuntimeError, "window"):
                    read_trial()
            rev["seconds"] = 5.0
            data[-1]["intervals"].pop()
            with self.assertRaisesRegex(RuntimeError, "interval"):
                read_trial()

    def test_interrupted_benchmark(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "unfinished.jsonl"
            path.write_text(json.dumps(dict(kind="fixture", args={})))
            with self.assertRaisesRegex(RuntimeError, "incomplete or concatenated"):
                list(trials(path))
        opts = dict(driver="cdc_ncm", mixed=True, repeat=1, adaptive=True)
        settings = dict(tx_timer_usecs="400")
        events = [dict(kind="fixture", args=opts, ifaces=["a", "b"]), dict(kind="idle", rtt={}),
                  dict(kind="profile", values=settings), dict(kind="profile", values=settings)]
        for direction, rate, back in list(workloads(opts))[:-1]:
            events.append(dict(kind="test", direction=direction, tcp_mbps=rate, return_mbps=back))
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "bench.jsonl"

            def reject(reason):
                path.write_text("".join(json.dumps(obj)+"\n" for obj in events))
                with self.assertRaisesRegex(RuntimeError, reason):
                    list(trials(path))

            reject("incomplete adaptive")
            for name in ("b", "a"):
                events.append(dict(kind="adaptive", iface=name, original_us=400, restored_us=400))
            reject("incomplete or misordered")
            events[-1]["restored_us"] = 5
            reject("incomplete adaptive")


if __name__ == "__main__":
    unittest.main()
