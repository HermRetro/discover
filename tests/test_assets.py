import unittest
from pathlib import Path
from unittest.mock import patch

from validation import smoke
from validation.listing import Block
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
