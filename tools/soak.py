"""Exercise the V9b EP0 handler in uCsim, without ever accessing USB."""
from pathlib import Path
import sys
import tempfile

from fixture import require
from image import build_image, intel_hex, read_hex, startup_image
from lab import reference
from rom_sim import RomSim, SEED


def main():
    sim, source, repeat, *ram = sys.argv[1:]
    count = int(repeat)
    require(1 <= count <= 255, "use 1..255 complete sweeps")
    original = reference(source, full=True)
    require(len(ram) <= 1, "optional fourth argument is the RAM build directory")
    directory = Path(ram[0]) if ram else Path(".")
    merged = bytearray(build_image(original, directory) if ram else startup_image(original, directory, SEED))
    script = read_hex("soak.ihx")
    require(min(script) == 0xc000 and max(script) < 0xdf00, "incorrect test location")
    # Replace the unused bank window in the emulator only.
    for address, b in script.items():
        merged[address] = b
    test = RomSim("ram" if ram else "startup", directory)
    test.start(merged)
    if ram:
        test.run(0x9399, 0x939c)
        test.write("sfr", 0xa8, [0x82])
    for p in (0, 1):
        test.submit({p: bytes.fromhex("00 09 01 00 00 00 00 00")})
        test.transfer(p, "01 0b 01 00 01 00 00 00")
    test.loop()
    test.loop()
    test.check("xram", 0x17ea, [1])
    test.write("xram", 0x1800, [count])
    test.log.extend(["break xram w 0x18ff", "run 0xc000"])
    test.check("xram", 0x18ff, [0xa5])
    test.check("xram", 0x1800, [0, 0, 0])
    test.check("xram", 0x17ea, [1])
    test.check("iram", 0x1f, [0, 0, 0])
    test.check("sfr", 0x81, [0xd4])
    test.check("sfr", 0xa0, [0])
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "soak.ihx"
        path.write_text(intel_hex(merged))
        test.execute(sim, str(path), "soak-ram" if ram else "soak", timeout=15+count*12)
    print(f"{2048*count} simulated control reads with byte comparisons and ROM timer enabled")


if __name__ == "__main__":
    main()
