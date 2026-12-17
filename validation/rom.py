"""HermRetro backend/game/cartridge.py compatibility plus bank and RAM checks."""

from .listing import require

MAX_ROM = 8 << 20
LOGO = bytes.fromhex(
    "ce ed 66 66 cc 0d 00 0b 03 73 00 83 00 0c 00 0d 00 08 11 1f 88 89 00 0e"
    "dc cc 6e e6 dd dd d9 99 bb bb 67 63 6e 0e ec cc dd dc 99 9f bb b9 33 3e"
)


def cartridge(data, path):
    size = len(data)
    require(
        32768 <= size <= MAX_ROM and data[0x148] <= 8 and size == 32768 << data[0x148],
        "ROM size disagrees with its header or exceeds 8 MiB.",
    )
    require(data[0x104:0x134] == LOGO, "Invalid cartridge logo.")
    require((-sum(data[0x134:0x14D]) - 25) & 255 == data[0x14D], "Invalid ROM header checksum.")
    require(
        (sum(data) - sum(data[0x14E:0x150])) & 65535 == int.from_bytes(data[0x14E:0x150], "big"),
        "Invalid ROM global checksum.",
    )
    require(
        (data[0x143] in (0x80, 0xC0)) == path.endswith(".gbc"), "ROM extension disagrees with colour flag."
    )
    kind, ram = data[0x147], data[0x149]
    require(
        kind == 0 or 0x0F <= kind <= 0x13 or 0x19 <= kind <= 0x1E,
        "Unsupported mapper. Use ROM only, MBC3 or MBC5.",
    )
    require(kind != 0 or size == 32768, "ROM only cannot switch banks.")
    require(not (0x0F <= kind <= 0x13 and size > 2 << 20), "MBC3 ROM exceeds its bank limit.")
    require(
        ram in (0, 2, 3, 4, 5) and (ram == 0) == (kind in (0, 0x0F, 0x11, 0x19, 0x1C)),
        "Invalid save RAM configuration.",
    )
    check_entry(data)
    if ram in (4, 5) and (kind < 0x19 or kind >= 0x1C):
        return ["Extended save RAM configuration. Verify saves on hardware."]
    return []


def check_entry(data):
    """Prove a dead entry only along unconditional, side-effect-free instructions.

    Before any state setup, interrupts are disabled and bank zero is fixed.
    Stop at the first instruction we cannot reason about, including HALT.
    """
    pc = 0x100
    seen = set()
    while 0 <= pc < 0x4000:
        require(pc not in seen, "ROM loops at startup before initializing the game.")
        seen.add(pc)
        op = data[pc]
        if pc == 0x150 and op in (0, 255):
            require(
                data[:0x100].strip(b"\0\xff") or data[pc:].strip(b"\0\xff"),
                "Missing program after the cartridge header.",
            )
        if op in (0x00, 0xF3):  # NOP, DI
            pc += 1
        elif op == 0xC3 and pc + 2 < 0x4000:  # JP nn
            pc = int.from_bytes(data[pc + 1 : pc + 3], "little")
        elif op == 0x18 and pc + 1 < 0x4000:  # JR e
            pc += 2 + int.from_bytes(data[pc + 1 : pc + 2], "little", signed=True)
        else:
            require(
                op not in (0xD3, 0xDB, 0xDD, 0xE3, 0xE4, 0xEB, 0xEC, 0xED, 0xF4, 0xFC, 0xFD),
                "Invalid instruction at cartridge startup.",
            )
            return
