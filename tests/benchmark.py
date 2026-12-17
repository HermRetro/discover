"""Run with python3 -m tests.benchmark next to a hermretro-site checkout."""

import contextlib
import copy
import hashlib
import io
import statistics
import time
from pathlib import Path
from unittest.mock import patch

from validation.verify import verify

from .fixtures import AUTHOR, Game, png


def cases(binary, artwork):
    game = Game(binary, artwork, artwork)
    yield "new", game, None
    old = copy.deepcopy(game.entry)
    game.entry["title"] = "Edited"
    yield "metadata", game, old
    old = copy.deepcopy(game.entry)
    game.files["discover/01.png"] = png(7)
    game.entry["screenshots"][0]["sha256"] = hashlib.sha256(png(7)).hexdigest()
    game.pin("b" * 40)
    yield "artwork", game, old
    old = copy.deepcopy(game.entry)
    # Restore the real ROM after a simulated earlier build.
    previous = bytearray(binary)
    previous[-1] ^= 1
    previous[0x14E:0x150] = bytes(2)
    previous[0x14E:0x150] = (sum(previous) & 65535).to_bytes(2, "big")
    game.files["build/game.gbc"] = bytes(previous)
    old["rom"]["sha256"] = game.card["romSha256"] = hashlib.sha256(previous).hexdigest()
    old["commit"] = "d" * 40
    game.pin(old["commit"])
    game.files["build/game.gbc"] = binary
    game.card["romSha256"] = game.entry["rom"]["sha256"]
    game.card["gameVersion"] = game.entry["version"] = "1.0.1"
    game.pin("c" * 40)
    yield "update", game, old


def main():
    site = Path(__file__).resolve().parents[2] / "hermretro-site"
    print("Median of five checks in ms, local GitHub fixtures, no network")
    for name in ("apex-sprint-gp", "starling-patrol", "clover-cup"):
        binary = (site / "public/roms" / (name + ".gbc")).read_bytes()
        artwork = (site / "assets/screens" / (name + ".png")).read_bytes()
        checks = {}
        for case, game, old in cases(binary, artwork):
            times = []
            for _ in range(5):
                with patch("validation.github.download", side_effect=game.fetch) as read:
                    with contextlib.redirect_stdout(io.StringIO()):
                        start = time.perf_counter()
                        warnings = verify(game.entry, old, AUTHOR, checks=checks)
                        times.append((time.perf_counter() - start) * 1000)
                    if warnings:
                        raise ValueError(warnings)
            print(f"{name:18} {case:10} {statistics.median(times):7.2f} ms, {read.call_count} reads")


if __name__ == "__main__":
    main()
