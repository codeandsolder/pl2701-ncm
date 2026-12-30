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
    if variant not in (".", "standalone", "large", "jumbo", "twelve"):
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
    (root / "startup.cmd").write_text("\n".join(l for l in test.log if not l.startswith("expression")))


def main():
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
        log = ROOT / "build/guest.log"
        with log.open("wb") as out:
            sp.run(cmd, stdin=sp.DEVNULL, stdout=out, stderr=sp.STDOUT, timeout=100, check=True)
        text = log.read_text(errors="replace")
        print(text[-3500:])
        if "GUEST TEST PASSED" not in text or any(tag in text for tag in
                                                ("BUG:", "WARNING:", "Oops:", "Kernel panic", "Traceback")):
            sys.exit("guest failure, inspect build/guest.log")


if __name__ == "__main__":
    main()
