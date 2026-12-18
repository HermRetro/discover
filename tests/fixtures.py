import hashlib
import json
import struct
import zlib

from validation.rom import LOGO

AUTHOR = {"login": "pixelbrook", "id": 42, "type": "User"}
REPO = "pixelbrook/test"
PIN = "a" * 40
IDLE = bytes.fromhex("f3 af e0 40 3e 91 e0 40 18 fe")  # Reset LCD and idle.


def encoded(obj):
    return json.dumps(obj, sort_keys=True, indent=2).encode() + b"\n"


def rom(kind=0, ram=0, colour=192, banks=0, program=IDLE):
    data = bytearray(32768 << banks)
    data[0x100:0x104] = bytes.fromhex("00 c3 50 01")
    data[0x104:0x134] = LOGO
    data[0x143] = colour
    data[0x147:0x14A] = bytes([kind, banks, ram])
    data[0x150 : 0x150 + len(program)] = program
    data[0x14D] = (-sum(data[0x134:0x14D]) - 25) & 255
    data[0x14E:0x150] = (sum(data) & 65535).to_bytes(2, "big")
    return bytes(data)


def chunk(name, body):
    return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))


def png(n=4, width=160, extra=b"", raw=None):
    header = struct.pack(">IIBBBBB", width, 144, 8, 0, 0, 0, 0)
    rows = (b"\0" + bytes(i % n for i in range(width))) * 144
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + extra
        + chunk(b"IDAT", zlib.compress(rows if raw is None else raw))
        + chunk(b"IEND", b"")
    )


def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


class Game:
    def __init__(self, binary=None, cover=None, shot=None):
        self.urls = {}
        self.files = {
            "build/game.gbc": binary or rom(),
            "cover.png": cover or png(),
            "LICENSE": b"Copyright PixelBrook\r\n",
            "discover/01.png": shot or png(7),
        }

        def asset(path):
            return {"path": path, "sha256": hashlib.sha256(self.files[path]).hexdigest()}

        self.entry = {
            "id": "123",
            "repository": REPO,
            "commit": PIN,
            "version": "1.0.0",
            "title": "New game",
            "description": "A game.",
            "genre": "Arcade",
            "changelog": "",
            "rom": asset("build/game.gbc"),
            "cover": asset("cover.png"),
            "screenshots": [asset("discover/01.png")],
        }
        self.card = {
            "format": 1,
            "id": "a" * 32,
            "title": "New game",
            "gameVersion": "1.0.0",
            "rom": "build/game.gbc",
            "romSha256": self.entry["rom"]["sha256"],
        }
        self.repo = {"id": 123, "full_name": REPO, "private": False, "owner": AUTHOR}
        self.pin()

    def pin(self, sha=PIN):
        self.entry["commit"] = sha
        self.files["game.json"] = encoded(self.card)
        tree = hashlib.sha1(sha.encode()).hexdigest()
        self.urls["https://api.github.com/repositories/123"] = encoded(self.repo)
        root = f"https://api.github.com/repos/{REPO}/git/"
        self.urls[root + "commits/" + sha] = encoded({"sha": sha, "tree": {"sha": tree}})
        items = []
        for path, data in self.files.items():
            items.append(
                {"path": path, "mode": "100644", "type": "blob", "size": len(data), "sha": blob(data)}
            )
            self.urls[f"https://raw.githubusercontent.com/{REPO}/{sha}/{path}"] = data
        self.urls[root + "trees/" + tree + "?recursive=1"] = encoded(
            {"tree": items, "truncated": False, "sha": tree}
        )

    def fetch(self, url, limit):
        data = self.urls[url]
        assert len(data) <= limit
        return data
