import copy
import hashlib
import unittest
from unittest.mock import patch

from validation import github
from validation.listing import Block, listing, parse, progression
from validation.verify import verify

from .fixtures import AUTHOR, Game, encoded, png, rom


class Listings(unittest.TestCase):
    def test_exact_fields(self):
        game = Game().entry
        self.assertEqual(listing(encoded(game), "123"), game)
        for change in (
            {"extra": True},
            {"genre": "Runner"},
            {"description": " "},
            {"title": " "},
            {"title": "a\nb"},
            {"id": "0123"},
            {"repository": "foo/.."},
            {"repository": "x/y@z"},
            {"commit": "HEAD"},
            {"commit": "A" * 40},
            {"version": "1.02.0"},
            {"version": "1.0.0-rc"},
            {"title": "x" * 65},
            {"description": "x" * 501},
            {"changelog": "x" * 1001},
            {"screenshots": []},
            {"screenshots": game["screenshots"] * 2},
            {"rom": game["cover"]},
            {"cover": dict(game["cover"], path="../cover.png")},
            {"rom": dict(game["rom"], extra="")},
            {"title": "ghp_" + "A" * 36},
            {"description": "/Users/person/secrets"},
            {"title": "\udabc"},
            {"changelog": "\u202e"},
        ):
            with self.subTest(fields=list(change)), self.assertRaises(Block):
                listing(encoded(game | change), "123")
        for data in (b'{"a":1,"a":2}', b'{"a":NaN}', b"[]", b"\xff"):
            with self.assertRaises(Block):
                parse(data)

    def test_semver(self):
        game = Game().entry
        progression(game, game)
        progression(dict(game, version="1.10.0"), dict(game, version="1.9.0"))
        for change in ({"version": "0.9.9"}, {"rom": dict(game["rom"], sha256="c" * 64)}):
            with self.assertRaises(Block):
                progression(game | change, game)


class Verification(unittest.TestCase):
    def setUp(self):
        self.g = Game()
        self.game = self.g.entry
        self.read = self.enterContext(patch("validation.github.download", side_effect=self.g.fetch))
        self.smoke = self.enterContext(patch("validation.verify.smoke", return_value=[]))

    def test_metadata_edit(self):
        self.assertEqual(verify(dict(self.game, description="Another"), self.game, AUTHOR), [])
        self.smoke.assert_not_called()
        self.assertEqual(len(self.read.call_args_list), 4)

    def test_new_pin_only_decodes_changed_assets(self):
        old = copy.deepcopy(self.game)
        data = self.g.files["discover/01.png"] = png(1)
        self.game["screenshots"][0]["sha256"] = hashlib.sha256(data).hexdigest()
        self.g.pin("b" * 40)
        self.assertIn("Single-colour", verify(self.game, old, AUTHOR)[0])
        self.smoke.assert_not_called()
        self.assertFalse(any(c.args[0].endswith(("game.gbc", "cover.png")) for c in self.read.call_args_list))

    def test_cannot_reuse_hash_after_blob_change(self):
        old = self.game.copy()
        self.g.files["build/game.gbc"] += b"junk"
        self.g.pin("b" * 40)
        with self.assertRaisesRegex(Block, "SHA-256"):
            verify(self.game, old, AUTHOR)

    def test_new_version_rechecks_rom(self):
        old = copy.deepcopy(self.game)
        binary = self.g.files["build/game.gbc"] = rom(kind=25, banks=2)
        self.game["version"] = self.g.card["gameVersion"] = "1.1.0"
        self.game["rom"]["sha256"] = self.g.card["romSha256"] = hashlib.sha256(binary).hexdigest()
        self.g.pin("b" * 40)
        self.assertEqual(verify(self.game, old, AUTHOR), [])
        self.smoke.assert_called_once_with(binary)

    def test_duplicate_screens_warn(self):
        self.game["screenshots"].append(dict(self.game["screenshots"][0], path="discover/02.png"))
        self.g.files["discover/02.png"] = self.g.files["discover/01.png"]
        self.g.pin()
        self.assertIn("Repeated", verify(self.game, None, AUTHOR)[0])

    def test_identity(self):
        old = self.game.copy()
        self.g.card["id"] = "b" * 32
        self.g.pin("b" * 40)
        with self.assertRaisesRegex(Block, "game ID"):
            verify(self.game, old, AUTHOR)

    def test_owner(self):
        for change in ({"id": 2}, {"private": True}, {"full_name": "other/x"}, {"owner": dict(AUTHOR, id=3)}):
            self.g.repo = Game().repo | change
            self.g.pin()
            with self.assertRaisesRegex(Block, "account|identity"):
                verify(self.game, None, AUTHOR)

    def test_card(self):
        for change in (
            {"format": 3},
            {"format": True},
            {"gameVersion": "1.2.0"},
            {"id": "123"},
            {"rom": "game.gb"},
            {"romAvailable": False},
            {"romSha256": "a" * 64},
        ):
            self.g.card = Game().card | change
            self.g.pin()
            with self.assertRaises(Block):
                verify(self.game, None, AUTHOR)

    def test_tree(self):
        normal = {"type": "blob", "mode": "100644", "path": "x", "size": 1}
        for other in (
            {"path": "X"},
            {"path": "../a"},
            {"mode": "120000"},
            {"type": "commit"},
            {"size": 21 << 20},
        ):
            with self.assertRaises(Block):
                github.files({"truncated": False, "tree": [normal, dict(normal, path="file") | other]})
        with self.assertRaises(Block):
            github.files({"truncated": True})

    def test_raw_blob_substitution(self):
        url = next(key for key in self.g.urls if key.endswith("cover.png"))
        self.g.urls[url] = png(8)
        with self.assertRaisesRegex(Block, "pinned Git blob"):
            verify(self.game, None, AUTHOR)


class Download(unittest.TestCase):
    def test_anonymous_bounded_request(self):
        with patch("validation.github.urllib.request.build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b"12345"
            with self.assertRaisesRegex(Block, "too large"):
                github.download("https://raw.githubusercontent.com/test/a", 4)
            response.read.assert_called_once_with(5)
            request = opener.return_value.open.call_args.args[0]
            self.assertIsNone(request.get_header("Authorization"))
            handler = opener.call_args.args[0]
            self.assertIsNone(handler.redirect_request(None, None, 301, "", {}, "https://example.org/"))

    def test_redirect_status_fails(self):
        with patch("validation.github.urllib.request.build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 302
            with self.assertRaises(Block):
                github.download("https://api.github.com/test", 12)
            response.read.assert_not_called()
