import struct
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from validation import smoke
from validation.listing import Block, Unavailable
from validation.png import image
from validation.rom import cartridge
from validation.verify import verify

from .fixtures import AUTHOR, Game, chunk, png, rom


class Assets(unittest.TestCase):
    def test_cartridge(self):
        self.assertEqual(cartridge(rom(colour=0), "build/game.gb"), [])
        self.assertTrue(cartridge(rom(kind=30, ram=4), "build/game.gbc"))
        for data in (
            rom(kind=1),
            rom(kind=16),
            rom(kind=17, ram=3),
            rom(banks=1),
            rom(colour=0),
            rom(kind=16, ram=1),
            rom(kind=16, ram=3, banks=7),
            b"bad",
            rom()[:-1],
        ):
            with self.assertRaises(Block):
                cartridge(data, "build/game.gbc")
        for offset in (0x104, 0x14D, 0x14F, 0x345, 0x148):
            data = bytearray(rom())
            data[offset] ^= 1
            with self.assertRaises(Block):
                cartridge(data, "build/game.gbc")

    def test_startup_traps_with_valid_checksums(self):
        for entry in ("", "ff", "d3", "18fe", "f3 c35001", "00 18fd"):
            with self.subTest(entry=entry), self.assertRaisesRegex(Block, "startup|Missing program"):
                cartridge(rom(program=bytes.fromhex(entry)), "build/game.gbc")

    def test_static_picture_is_reviewable(self):
        # Draw a striped tile on a monochrome display, then intentionally idle.
        data = rom(colour=0, program=bytes.fromhex("f3af e040 3ee4 e047 3eaa ea0080 3e91 e040 18fe"))
        self.assertEqual(cartridge(data, "build/game.gb"), [])
        self.assertEqual(smoke.trial(data), b"static")
        self.assertIn("Review startup", smoke.smoke(data)[0])

    def test_illegal_instruction_after_setup_fails_in_emulator(self):
        data = rom(program=bytes.fromhex("3e01 d3"))
        self.assertEqual(cartridge(data, "build/game.gbc"), [])
        with self.assertRaisesRegex(Block, "Two emulator runs"):
            smoke.smoke(data)

    def test_one_change_then_idle_warns(self):
        code = (
            "f3af e040 3ee4 e047 3eaa ea0080 3e91 e040 16 05 01 00 00 0b 78 b1 20 fb 15 20 f5 3e1b e047 18fe"
        )
        data = rom(colour=0, program=bytes.fromhex(code))
        self.assertEqual(smoke.trial(data), b"limited")
        self.assertIn("Review startup", smoke.smoke(data)[0])

    def test_runner_failures_never_declare_a_bad_cartridge(self):
        for pair in ([b"failed", b"failed"], [b"invalid", b"timeout"], [b"timeout", b"invalid"]):
            with patch.object(smoke, "trial", side_effect=pair), self.assertRaises(Unavailable):
                smoke.smoke(rom())
        with patch("validation.smoke.subprocess.run", side_effect=OSError), self.assertRaises(Unavailable):
            smoke.smoke(rom())

    def test_emulator_boundary(self):
        data = rom()
        with patch("validation.smoke.subprocess.run") as launch:
            smoke.trial(data)
        (command,) = launch.call_args.args
        options = launch.call_args.kwargs
        self.assertEqual(options["env"], {})
        self.assertEqual(options["input"], data)
        self.assertEqual(options["cwd"], smoke.HERE)
        self.assertEqual(options["preexec_fn"], smoke.limits)
        self.assertEqual(options["timeout"], 8)
        self.assertIn("--permission", command)
        self.assertEqual(
            [arg for arg in command if arg.startswith("--allow-")],
            [f"--allow-fs-read={smoke.HERE / 'vendor'}"],
        )
        self.assertEqual(command[-1], str(smoke.HERE / "smoke.cjs"))

    def test_pixel_equivalence_and_transparency(self):
        def picture(kind, row, depth=8, palette=b""):
            header = struct.pack(">IIBBBBB", 160, 144, depth, kind, 0, 0, 0)
            return (
                png()[:8]
                + chunk(b"IHDR", header)
                + palette
                + chunk(b"IDAT", zlib.compress((b"\0" + row) * 144))
                + chunk(b"IEND", b"")
            )

        levels = bytes(range(0, 256, 85))
        rgb = b"".join(bytes([x]) * 3 for x in levels)
        rgba = b"".join(bytes([x]) * 3 + b"\xff" for x in levels)
        gray_alpha = b"".join(bytes([x, 255]) for x in levels)
        expected = image(picture(2, rgb * 40), True)
        self.assertEqual(expected[1], 4)
        for data in (
            picture(0, levels * 40),
            picture(0, b"\x1b" * 40, 2),
            picture(3, b"\x1b" * 40, 2, chunk(b"PLTE", rgb)),
            picture(4, gray_alpha * 40),
            picture(6, rgba * 40),
        ):
            self.assertEqual(image(data, True), expected)
        for data in (
            picture(3, b"\x1b" * 40, 2, chunk(b"PLTE", rgb[:9])),
            picture(3, b"\x1b" * 40, 2, chunk(b"PLTE", rgb) + chunk(b"tRNS", bytes(4))),
            picture(4, bytes(320)),
            picture(6, bytes(640)),
            png(extra=chunk(b"sRGB", b"\x04")),
            png(extra=chunk(b"gAMA", bytes(4))),
            png()[:-12] + chunk(b"IDAT", zlib.compress(b"hidden")) + png()[-12:],
        ):
            with self.assertRaises(Block):
                image(data, False)

    def test_rgba_filter_uses_the_previous_row_with_alpha(self):
        # Up, Average and Paeth refer back to the complete decoded row.
        header = struct.pack(">IIBBBBB", 160, 144, 8, 6, 0, 0, 0)
        row = bytes.fromhex("000000ff 0000ffff 00ff00ff ff0000ff") * 40
        prefix = png()[:8] + chunk(b"IHDR", header)

        def encoded(raw):
            return prefix + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")

        expected = image(encoded((b"\0" + row) * 144), True)
        self.assertEqual(expected[1], 4)
        for mode in (2, 4):
            with self.subTest(mode=mode):
                raw = b"\0" + row + (bytes([mode]) + bytes(len(row))) * 143
                self.assertEqual(image(encoded(raw), True), expected)

    def test_png(self):
        self.assertEqual(image(png(32), True)[1], 32)
        self.assertEqual(image(png(39), False)[1], 39)
        for data in (
            png(2),
            png(33),
            png(width=159),
            png()[:-1],
            png() + b"junk",
            png(raw=bytes(3 << 20)),
            png(raw=bytes(20)),
            png(raw=b"\x05" * (161 * 144)),
            png(extra=chunk(b"acTL", bytes(8))),
            png(extra=chunk(b"iCCP", b"no")),
            png(extra=chunk(b"tRNS", b"\0\0")),
            png().replace(b"IDAT", b"BAD!"),
        ):
            with self.assertRaises(Block):
                image(data, True)

    def test_idle_cartridge_warns(self):
        self.assertIn(smoke.trial(rom()), (b"no-video", b"static"))
        self.assertTrue(smoke.smoke(rom()))

    def test_repeat_failure_blocks(self):
        with patch.object(smoke, "trial", side_effect=[b"timeout", b"pass"]):
            self.assertTrue(smoke.smoke(rom()))
        with patch.object(smoke, "trial", side_effect=[b"failed", b"timeout"]), self.assertRaises(Block):
            smoke.smoke(rom())

    def test_real_games(self):
        site = Path(__file__).resolve().parents[2] / "hermretro-site"
        if not site.is_dir():
            self.skipTest("Optional local hermretro-site checkout is absent")
        for name in ("apex-sprint-gp", "starling-patrol", "clover-cup"):
            with self.subTest(name=name):
                binary = (site / "public/roms" / (name + ".gbc")).read_bytes()
                artwork = (site / "assets/screens" / (name + ".png")).read_bytes()
                game = Game(binary, artwork, artwork)
                with patch("validation.github.download", game.fetch):
                    self.assertEqual(verify(game.entry, None, AUTHOR), [])
