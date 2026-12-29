"""PL2701 mask ROM ABI. Assemble the loader-free simulator patch in memory."""
from fixture import require
from image import ljmp, read_hex, symbols

# Default destination of each three-byte ROM gate, starting at E010.
# Addresses are specific to the mask ROM in the development cable.
TARGETS = (
    0x2416, 0x2800, 0x6c0b, 0xa864, 0xbfbb, 0x57fd, 0xbf38, 0x97fc,
    0xbfb5, 0xbfbe, 0x000a, 0x42f0, 0x9173, 0x82d1, 0x9740, 0xa929,
    0x3000, 0x9b4e, 0x39fe, 0x0800, 0x790d, 0xa37e, 0x2000, 0x9228,
    0x7000, 0x64fe, 0xbca0, 0x83bb, 0x5800, 0x0056, 0xba21, 0xa2a9,
    0xb6cb, 0x17de, 0xb0e5, 0x90bb, 0x7d0f, 0xa9eb, 0x8b42, 0x6000,
    0xb8cc, 0xacea, 0xbb10, 0xb9fd, 0x9edc, 0x9e61, 0xb800, 0xadf3,
    0xad46, 0x7396, 0xbc1b, 0x827a, 0xbdfa, 0x9a39, 0x4800, 0x544b,
    0x9ac5, 0x6e9e, 0xb09b, 0xa161, 0x80f1, 0x6ab9, 0x7efd, 0xba8a,
    0x8576, 0x96a5, 0xbaac, 0x7137, 0x7c14, 0x3d31, 0xb868, 0x45dc,
    0xa450, 0xa4b8, 0xb000, 0x9c5b, 0xaa4c, 0x9893, 0x89a3, 0x864f,
)
DEFAULT_TABLE = b"".join(map(ljmp, TARGETS))
HOOKS = {0xe028: "provision", 0xe031: "poll_entry", 0xe067: "setup_entry", 0xe076: "event_entry"}
# Skip RNDIS, storage, HID and other original class registration.
SKIP = (0xe01f, 0xe022, 0xe025, 0xe0a3)


def standalone_patch(directory, seed):
    """Use only the new code and mask-ROM entry points, no factory or lab patch."""
    code = read_hex(directory / "active.ihx")
    names = symbols(directory / "active.map")
    require("load_region" not in names and 0xe100 == min(code) <= max(code) < 0xfff4,
            "need standalone firmware")
    require(len(DEFAULT_TABLE) == 240 and len(seed) == 6, "bad ROM interface or seed")
    image = bytearray(65536)
    image[0xe000:0xe004] = bytes.fromhex("06 7b 27 01")
    image[0xe010:0xe100] = DEFAULT_TABLE
    for where in SKIP:
        image[where:where+3] = ljmp(0x000a)  # ROM RET
    for where, entry in HOOKS.items():
        dest = names[entry]
        require(dest in code, f"invalid {entry} address")
        image[where:where+3] = ljmp(dest)
    for address, b in code.items():
        image[address] = b
    image[0xfff4:0xfffa] = seed
    image[0xfffc:] = b"JUMP"
    return bytes(image[0xe000:])
