import copy
import hashlib
import json
import unittest
import urllib.error
from threading import Barrier
from unittest.mock import MagicMock, patch

from validation import github
from validation.listing import Block, Unavailable, listing, parse, progression
from validation.verify import verify

from .fixtures import AUTHOR, Game, chunk, encoded, png, rom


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
            {"description": "Hello\n/home/person/private"},
            {"description": "C:\\Users\\name\\private"},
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

    def accepted(self):
        checks = {}
        verify(self.game, None, AUTHOR, checks=checks)
        self.read.reset_mock()
        self.smoke.reset_mock()
        return checks

    def test_requires_a_valid_license_even_with_reusable_assets(self):
        checks = self.accepted()
        old = self.game.copy()
        for data in (None, b"", b"\xef\xbb\xbf \t", b"bad\xff", b"A\0B", b"x" * 65537):
            with self.subTest(data=str(data)[:20]):
                if data is None:
                    del self.g.files["LICENSE"]
                else:
                    self.g.files["LICENSE"] = data
                self.g.pin("b" * 40)
                with self.assertRaisesRegex(Block, "LICENSE"):
                    verify(self.game, old, AUTHOR, checks=checks)
        self.g.files["LICENSE"] = "©".encode().ljust(65536)
        self.g.pin("b" * 40)
        self.assertEqual(verify(self.game, old, AUTHOR, checks=checks), [])
        self.smoke.assert_not_called()

    def test_license_must_match_the_pinned_blob(self):
        url = next(key for key in self.g.urls if key.endswith("/LICENSE"))
        self.g.urls[url] = b"Changed"
        with self.assertRaisesRegex(Block, "LICENSE differs"):
            verify(self.game, None, AUTHOR)

    def test_warning_evidence_follows_only_unchanged_files(self):
        self.smoke.return_value = ["Limited motion"]
        self.g.files["discover/01.png"] = png(1)
        self.game["screenshots"][0]["sha256"] = hashlib.sha256(png(1)).hexdigest()
        self.g.pin()
        checks = self.accepted()
        result = verify(dict(self.game, title="Renamed"), self.game, AUTHOR, checks=checks)
        self.assertIn("Single-colour", result[0])
        self.assertEqual(result[-1], "Limited motion")
        old = copy.deepcopy(self.game)
        self.g.files["discover/01.png"] = png(7)
        self.game["screenshots"][0]["sha256"] = hashlib.sha256(png(7)).hexdigest()
        self.g.pin("b" * 40)
        self.assertEqual(verify(self.game, old, AUTHOR, checks=checks), ["Limited motion"])
        self.smoke.assert_not_called()

    def test_reencoded_duplicate_matches_an_unchanged_screenshot(self):
        checks = self.accepted()
        old = copy.deepcopy(self.game)
        path = "discover/02.png"
        data = png(7, extra=chunk(b"sRGB", b"\0"))
        self.g.files[path] = data
        self.game["screenshots"].append({"path": path, "sha256": hashlib.sha256(data).hexdigest()})
        self.g.pin("b" * 40)
        self.assertIn("Repeated", verify(self.game, old, AUTHOR, checks=checks)[0])
        self.smoke.assert_not_called()

    def test_failed_check_preserves_previous_results(self):
        checks = self.accepted()
        saved = copy.deepcopy(checks)
        old = copy.deepcopy(self.game)
        data = self.g.files["discover/01.png"] = b"invalid"
        self.game["screenshots"][0]["sha256"] = hashlib.sha256(data).hexdigest()
        self.g.pin("b" * 40)
        with self.assertRaises(Block):
            verify(self.game, old, AUTHOR, checks=checks)
        self.assertEqual(checks, saved)

    def test_missing_evidence_requires_fresh_validation(self):
        verify(self.game, self.game, AUTHOR, checks={})
        self.smoke.assert_called_once()

    def test_card_overlaps_assets(self):
        waiting = Barrier(2, timeout=3)

        def fetch(url, limit):
            if url.endswith(("/game.json", "/build/game.gbc")):
                waiting.wait()
            return self.g.fetch(url, limit)

        self.read.side_effect = fetch
        verify(self.game, None, AUTHOR)

    def test_metadata_edit(self):
        self.assertEqual(
            verify(dict(self.game, description="Another"), self.game, AUTHOR, checks=self.accepted()), []
        )
        self.smoke.assert_not_called()
        self.assertEqual(len(self.read.call_args_list), 5)

    def test_new_pin_only_decodes_changed_assets(self):
        checks = self.accepted()
        old = copy.deepcopy(self.game)
        data = self.g.files["discover/01.png"] = png(1)
        self.game["screenshots"][0]["sha256"] = hashlib.sha256(data).hexdigest()
        self.g.pin("b" * 40)
        self.assertIn("Single-colour", verify(self.game, old, AUTHOR, checks=checks)[0])
        self.smoke.assert_not_called()
        self.assertFalse(any(c.args[0].endswith(("game.gbc", "cover.png")) for c in self.read.call_args_list))

    def test_cannot_reuse_hash_after_blob_change(self):
        checks = self.accepted()
        old = self.game.copy()
        self.g.files["build/game.gbc"] += b"junk"
        self.g.pin("b" * 40)
        with self.assertRaisesRegex(Block, "SHA-256"):
            verify(self.game, old, AUTHOR, checks=checks)

    def test_new_version_rechecks_rom(self):
        checks = self.accepted()
        old = copy.deepcopy(self.game)
        binary = self.g.files["build/game.gbc"] = rom(kind=25, banks=2)
        self.game["version"] = self.g.card["gameVersion"] = "1.1.0"
        self.game["rom"]["sha256"] = self.g.card["romSha256"] = hashlib.sha256(binary).hexdigest()
        self.g.pin("b" * 40)
        self.assertEqual(verify(self.game, old, AUTHOR, checks=checks), [])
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

    def test_cannot_spoof_personal_ownership(self):
        for author in (dict(AUTHOR, type="Bot"), dict(AUTHOR, login="other"), dict(AUTHOR, id=42.0)):
            with self.assertRaisesRegex(Block, "account"):
                verify(self.game, None, author)
        self.assertTrue(all("/repositories/" in call.args[0] for call in self.read.call_args_list))
        self.smoke.assert_not_called()

    def test_different_pins_overlap_without_reading_source(self):
        checks = self.accepted()
        old = self.game.copy()
        self.g.files["tools/postinstall.js"] = b"throw Error('never read me')"
        self.g.pin("b" * 40)
        waiting = Barrier(2, timeout=3)

        def fetch(url, limit):
            if "/git/commits/" in url:
                waiting.wait()
            return self.g.fetch(url, limit)

        self.read.side_effect = fetch
        self.assertEqual(verify(self.game, old, AUTHOR, checks=checks), [])
        raw = [call.args[0] for call in self.read.call_args_list if "raw.githubusercontent" in call.args[0]]
        self.assertCountEqual([url.split("/")[-1] for url in raw], ["game.json", "game.json", "LICENSE"])
        self.smoke.assert_not_called()

    def test_bad_pinned_revision_and_file(self):
        for segment, field, value in (
            ("commits/", "sha", "c" * 40),
            ("trees/", "sha", "c" * 40),
            ("trees/", "truncated", True),
            ("trees/", "mode", "100755"),
            ("trees/", "size", 0),
            ("trees/", "size", (8 << 20) + 1),
            ("trees/", "size", 32769),
        ):
            with self.subTest(segment=segment, field=field, value=value):
                url = next(url for url in self.g.urls if segment in url)
                response = json.loads(self.g.urls[url])
                item = response["tree"][0] if field in ("mode", "size") else response
                item[field] = value
                with patch.dict(self.g.urls, {url: encoded(response)}), self.assertRaises(Block):
                    verify(self.game, None, AUTHOR)
        self.smoke.assert_not_called()

    def test_tree_limits_and_parent_collisions(self):
        item = {"type": "blob", "mode": "100644", "path": "x", "size": 1, "sha": "a" * 40}
        directory = dict(item, type="tree", mode="040000")
        for entries in (
            [dict(item, path="x" * 256)],
            [dict(item, path="é" * 128)],
            [dict(item, path="x/" * 64 + "x")],
            [dict(item, path=("x" * 205 + "/") * 5 + "x")],
            [dict(item, path="a/.Git/config")],
            [dict(item, path="C:/temp/private")],
            [dict(item, path="a\u202eb")],
            [dict(item, path="A/a"), dict(item, path="a/b")],
            [dict(item, path="É/a"), dict(item, path="e\u0301/b")],
            [item, dict(item, path="x/y")],
            [dict(directory, mode="120000")],
            [dict(item, size=True)],
            [dict(item, sha="invalid")],
            [directory] * 10001,
            [dict(item, path=str(i)) for i in range(5001)],
            [dict(item, path=str(i), size=20 << 20) for i in range(3)],
        ):
            with self.assertRaises(Block):
                github.files({"truncated": False, "tree": entries})
        entries = [directory, dict(item, path="x/" + "a" * 255, mode="100755")]
        self.assertEqual(len(github.files({"truncated": False, "tree": entries})), 1)

    def test_tree(self):
        normal = {"sha": "a" * 40, "type": "blob", "mode": "100644", "path": "x", "size": 1}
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
        self.g.urls[url] = self.g.urls[url][::-1]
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

    def test_only_transient_reads_retry_once(self):
        url = "https://api.github.com/test"
        with patch("validation.github.urllib.request.build_opener") as opener:
            connection = opener.return_value.open
            success = MagicMock()
            response = success.__enter__.return_value
            response.status = 200
            response.read.return_value = b"ok"
            for error in (TimeoutError(), urllib.error.HTTPError(url, 503, "", {}, None)):
                connection.side_effect = [error, success]
                self.assertEqual(github.download(url, 2), b"ok")
            for code, headers in ((403, {}), (429, {}), (503, {"Retry-After": "5"}), (404, {})):
                connection.side_effect = [urllib.error.HTTPError(url, code, "", headers, None)]
                with self.assertRaises(Unavailable if code != 404 else Block):
                    github.download(url, 2)
            connection.side_effect = [TimeoutError(), TimeoutError(), success]
            with self.assertRaises(Block):
                github.download(url, 2)

    def test_redirect_status_fails(self):
        with patch("validation.github.urllib.request.build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 302
            with self.assertRaises(Block):
                github.download("https://api.github.com/test", 12)
            response.read.assert_not_called()
