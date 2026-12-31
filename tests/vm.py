"""Boot a diskless, isolated Linux guest. No modules or devices on the host."""
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess as sp
import sys
import sysconfig
import tempfile


ROOT = Path(__file__).resolve().parents[1]
KERNEL = os.environ.get("TEST_KERNEL", platform.release())
MODULES = Path("/usr/lib/modules") / KERNEL


def reply_size(workload, override):
    """Optional independent TCP probes during an iperf3 workload."""
    if override is None:
        return 4096 if workload in ("interactive", "window", "busy") else 0
    if workload in ("bursts", "followups"):
        sys.exit("TEST_REPLY_BYTES requires a background transfer")
    if override not in ("64", "4096", "65536"):
        sys.exit("expected 64, 4096 or 65536 for TEST_REPLY_BYTES")
    return int(override)


def put(root, source, target=None):
    target = root / str(target or source).lstrip("/")
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        target.chmod(0o755)


def program(root, path, target=None):
    put(root, path, target)
    listing = sp.check_output(["ldd", path], text=True)
    for dependency in re.findall(r"(?:=> |^\s*)(/\S+) ", listing, re.M):
        put(root, dependency)


def prepare(root):
    for d in ("dev", "proc", "sys", "run", "etc", "tmp", "var/run"):
        (root / d).mkdir(parents=True)
    (root / "etc/passwd").write_text("root:x:0:0:root:/:/usr/bin/sh\n")
    for exe in ("sh", "mount", "ip", "insmod", "ping", "ethtool", "python3", "sleep"):
        program(root, Path("/usr/bin") / exe)
    stdlib = Path(sysconfig.get_path("stdlib"))
    for source in stdlib.rglob("*.py"):
        if not {"test", "tests", "site-packages", "idlelib", "ensurepip"}.intersection(source.parts):
            put(root, source)
    for name in ("_socket", "_ctypes", "select", "array", "math", "fcntl", "_posixsubprocess",
                 "_struct", "_random", "_json", "_bisect", "_heapq", "_sha2", "_statistics",
                 "_datetime", "binascii", "zlib", "unicodedata", "_md5", "_blake2", "_sha1", "_sha3"):
        for path in (stdlib / "lib-dynload").glob(name + ".*.so"):
            program(root, path)
    program(root, Path(shutil.which(sys.argv[1]) or sys.argv[1]), "s51")
    variant = sys.argv[2] if len(sys.argv) > 2 else "."
    if variant not in (".", "standalone", "large", "jumbo", "latency", "mtu3750", "mtu7500", "twelve"):
        sys.exit("unknown firmware variant")
    build = ROOT / "build" / variant
    if len(sys.argv) > 3:
        prepare_rom(root, build, sys.argv[3])
    else:
        put(root, build / "active.ihx", "active.ihx")
    put(root, build / "active.map", "active.map")
    if variant != ".":
        (root / variant).touch()
    if os.environ.get("TEST_QUEUES"):
        put(root, ROOT / "tests/queues.py", "queues.py")
        put(root, ROOT / "tools/tune.py", "tune.py")
        if os.environ["TEST_QUEUES"] != "1":
            (root / "queue-mtu").write_text(str(int(os.environ["TEST_QUEUES"])))
    if os.environ.get("TEST_TIMERS"):
        (root / "timers").touch()
    if os.environ.get("TEST_TUNING"):
        if os.environ["TEST_TUNING"] not in ("default", "reverse"):
            sys.exit("select default or reverse for the tuning comparison")
        workload = os.environ.get("TEST_LOAD", "mixed")
        if workload not in ("mixed", "udp", "multi", "bursts", "followups", "busy", "interactive", "window"):
            sys.exit("select mixed, udp, multi, bursts, followups, busy, interactive or window for TEST_LOAD")
        default_mtu = {"jumbo": 8178, "mtu3750": 3750, "mtu7500": 7500}.get(variant, 1500)
        mtu = int(os.environ.get("TEST_MTU", str(default_mtu)))
        if not 1280 <= mtu <= (1500 if os.environ.get("TEST_HS") else 8178):
            sys.exit("TEST_MTU outside guest driver limits")
        (root / "test-mtu").write_text(str(mtu))
        (root / "workload").write_text(workload)
        (root / "reply-bytes").write_text(str(reply_size(workload, os.environ.get("TEST_REPLY_BYTES"))))
        if workload == "followups":
            size = int(os.environ.get("TEST_DOWNLOAD_KIB", "4096"))
            if size not in (256, 1024, 4096):
                sys.exit("expected 256, 1024 or 4096 for TEST_DOWNLOAD_KIB")
            (root / "download-bytes").write_text(str(size*1024))
        elif workload != "bursts":
            program(root, Path("/usr/bin/iperf3"))
            program(root, Path("/usr/bin/tc"))
        if workload == "udp":
            program(root, Path("/usr/bin/cat"))
            size = int(os.environ.get("TEST_UDP_BUFFER", "0"))
            if size < 0:
                sys.exit("expected a non-negative TEST_UDP_BUFFER")
            (root / "udp-buffer").write_text(str(size))
            burst = int(os.environ.get("TEST_UDP_BURST", "1"))
            if not 1 <= burst <= 1000:
                sys.exit("expected 1..1000 packets per TEST_UDP_BURST")
            (root / "udp-burst").write_text(str(burst))
            back = int(os.environ.get("TEST_RETURN_MBPS", "0"))
            if back < 0:
                sys.exit("expected a non-negative TEST_RETURN_MBPS")
            (root / "return-mbps").write_text(str(back))
        if workload == "window":
            size = int(os.environ.get("TEST_TCP_BUFFER", "262144"))
            if size <= 0 or variant == "latency":
                sys.exit("the TCP window comparison needs a positive buffer and a batching profile")
            (root / "tcp-buffer").write_text(str(size))
        put(root, ROOT / "tools/tune.py", "tune.py")
        put(root, ROOT / "tests/tuning.py", "tuning.py")
        if os.environ.get("TEST_TUNING") == "reverse":
            (root / "reverse-order").touch()
    if os.environ.get("TEST_HS"):
        if variant != "standalone":
            sys.exit("USB 2 tests require the standalone patch")
        (root / "high-speed").touch()
    put(root, ROOT / "tests/controller.py", "controller.py")
    for script in ("fixture", "autolink", "check", "bench"):
        put(root, ROOT / "tools" / (script + ".py"), script + ".py")
    put(root, ROOT / "tests/guest.py", "guest.py")
    modules = []
    for driver in ("vhci_hcd", "cdc_ncm"):
        lines = sp.check_output(["modprobe", "--set-version", KERNEL, "--show-depends", driver],
                                text=True).splitlines()
        for line in lines:
            if line.startswith("insmod "):
                path = Path(line.split()[1])
                if path.name not in modules:
                    modules.append(path.name)
                    put(root, path, path.name)
    init = root / "init"
    init.write_text("""#!/usr/bin/sh
export PATH=/usr/bin PYTHON_COLORS=0
mount -t devtmpfs devtmpfs /dev
exec </dev/console >/dev/console 2>&1
mount -t proc proc /proc
mount -t sysfs sys /sys
mount -t tmpfs tmpfs /run
echo pl2701 > /run/firmware-test-guest
ip link set lo up
""" + "".join(f"insmod /{m} || exit 1\n" for m in modules) + """
python3 -B -S -u /guest.py && echo "GUEST TEST PASSED"
# Let the emulated UART finish before sysrq logs to the same console.
sleep 0.2
echo o >/proc/sysrq-trigger
exec sleep 10
""")
    init.chmod(0o755)


def prepare_rom(root, build, path):
    # Use only the mask ROM. No part of the vendor patch is needed.
    sys.path.insert(0, str(ROOT / "tools"))
    from image import intel_hex
    from lab import reference
    from rom_sim import RomSim, SEED
    from standalone import standalone_patch

    image = reference(path, full=True)[:0xe000] + standalone_patch(build, SEED)
    test = RomSim("standalone", build)
    test.start(image)
    (root / "active.ihx").write_text(intel_hex(image))
    (root / "startup.cmd").write_text("\n".join(line for line in test.log if not line.startswith("expression")))


def boot(log):
    kernel = MODULES / "vmlinuz"
    if not kernel.is_file():
        sys.exit(f"need a readable Linux kernel at {kernel}")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work) / "root"
        root.mkdir()
        prepare(root)
        initrd = Path(work) / "initrd"
        listing = "".join(str(f.relative_to(root)) + "\n" for f in sorted(root.rglob("*")))
        with initrd.open("wb") as file:
            sp.run(["bsdcpio", "-o", "--format", "newc"], input=listing.encode(),
                   cwd=root, stdout=file, check=True)
        cpu = ["-accel", "kvm", "-cpu", "host"] if os.access("/dev/kvm", os.R_OK | os.W_OK) else [
            "-accel", "tcg", "-cpu", "max"]
        cmd = ["qemu-system-x86_64", "-nodefaults", "-no-reboot", "-display", "none",
               "-monitor", "none", "-serial", "stdio", "-nic", "none", *cpu, "-smp", "2",
               "-m", "768", "-kernel", kernel, "-initrd", initrd,
               "-append", "console=ttyS0 panic=-1 quiet loglevel=4"]
        with log.open("wb") as out:
            try:
                sp.run(cmd, stdin=sp.DEVNULL, stdout=out, stderr=sp.STDOUT, timeout=100, check=True)
            except sp.TimeoutExpired:
                sys.exit(f"guest timed out after 100 seconds, inspect {log}")
        text = log.read_text(errors="replace")
        failed = "GUEST TEST PASSED" not in text or any(tag in text for tag in
                                                       ("BUG:", "WARNING:", "Oops:", "Kernel panic", "Traceback"))
        if failed or log.name == "guest.log":
            print(text[-3500:])
        if failed:
            sys.exit(f"guest failure, inspect {log}")


def main():
    if os.environ.get("TEST_TUNING") != "both":
        return boot(ROOT / "build/guest.log")

    # Keep both complete serial logs, even if a later boot or report
    # fails. Include the run ID in each name for combining CSVs later.
    directory = Path(tempfile.mkdtemp(dir=ROOT / "build", prefix="tuning-"))
    logs = []
    workload = os.environ.get("TEST_LOAD", "mixed")
    try:
        for order in ("default", "reverse"):
            os.environ["TEST_TUNING"] = order
            log = directory / f"{directory.name}-{order}.log"
            print(f"Running {workload} in {order} order on {KERNEL}, saving {log}", flush=True)
            boot(log)
            logs.append(log)
    finally:
        os.environ["TEST_TUNING"] = "both"

    reports = ("tuning",)
    if workload == "mixed":
        reports = ("tuning", "requests")
    elif workload in ("bursts", "followups"):
        reports = ("requests",)
    for kind in reports:
        cmd = [sys.executable, "-B", ROOT / "tools/report.py", "--"+kind, *logs]
        sp.run(cmd, check=True)
        with (directory / f"{kind}.csv").open("w") as file:
            sp.run([*cmd, "--csv"], stdout=file, check=True)
    print(f"Saved logs and CSVs in {directory}")


if __name__ == "__main__":
    main()
