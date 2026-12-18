import contextlib
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from validation import catalogue
from validation.listing import Block

from .fixtures import AUTHOR, Game, blob, encoded, rom

PATH = "games/123.json"


def git(*args, data=b""):
    return subprocess.check_output(["git", *args], input=data).decode().strip()


def tree(parent, files):
    # Build anonymous Git objects in a disposable fixture. Never switch the source checkout.
    git("read-tree", parent if parent else "--empty")
    for path, value in files.items():
        if value is None:
            git("update-index", "--force-remove", path)
            continue
        mode, data = value
        blob = git("hash-object", "-w", "--stdin", data=data)
        git("update-index", "--add", "--cacheinfo", mode, blob, path)
    lines = ["tree " + git("write-tree")]
    if parent:
        lines.append("parent " + parent)
    person = "Tester <tester@example.invalid> 1700000000 +0000"
    lines += ["author " + person, "committer " + person, "", "fixture", ""]
    return git("hash-object", "-w", "-t", "commit", "--stdin", data="\n".join(lines).encode())


class PullRequest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd()))
        self.enterContext(contextlib.chdir(tmp))
        git("init", "--quiet", "--initial-branch=main")
        self.game = Game()
        self.base = tree(None, {"games/.gitkeep": ("100644", b"")})
        git("update-ref", "refs/heads/main", self.base)
        self.good = ("100644", encoded(self.game.entry))
        self.head = tree(self.base, {PATH: self.good})
        git("update-ref", "refs/pull/17/head", self.head)
        git("remote", "add", "origin", ".")
        Path("games").mkdir()
        self.pr = {
            "number": 17,
            "user": AUTHOR,
            "changed_files": 1,
            "head": {"sha": self.head, "repo": {"owner": AUTHOR, "fork": True}},
            "base": {"sha": self.base, "ref": "main", "repo": {"full_name": catalogue.REPO}},
        }
        self.enterContext(patch("validation.github.download", self.game.fetch))

    def test_single_file_from_fork_with_idle_game(self):
        result = catalogue.check_pr(self.pr)
        self.assertIn("Review startup", result[0])
        self.assertFalse(Path(PATH).exists())
        self.assertEqual(git("rev-parse", "HEAD"), self.base)

    def test_bad_event(self):
        for change in (
            {"changed_files": 2},
            {"user": dict(AUTHOR, id=5)},
            {"head": dict(self.pr["head"], sha=self.base)},
        ):
            with self.assertRaises(Block):
                catalogue.check_pr(self.pr | change)

    def test_reject_other_changes(self):
        for files in (
            {PATH: self.good, ".github/workflows/verify.yml": self.good},
            {"catalogue.json": self.good},
            {"games/123.json\n": self.good},
            {PATH: ("100755", self.good[1])},
            {PATH: ("120000", b"../catalogue.json")},
            {PATH: ("100644", b" " * 65537)},
            {"games/456.json": self.good},
        ):
            with self.assertRaises(Block):
                catalogue.candidate(self.base, tree(self.base, files))
        with self.assertRaises(Block):
            catalogue.candidate(self.head, tree(self.head, {PATH: None}))

    def test_race_same_game(self):
        new = tree(self.base, {PATH: ("100644", b"other")})
        with self.assertRaisesRegex(Block, "changed on main"):
            catalogue.candidate(new, self.head)
        unrelated = tree(self.base, {"catalogue.json": self.good})
        self.assertEqual(catalogue.candidate(unrelated, self.head), self.game.entry)

    def test_publish_merged_listing_then_noop(self):
        git("update-ref", "refs/heads/main", self.head)
        Path(PATH).write_bytes(self.good[1])
        catalogue.CATALOGUE.write_bytes(catalogue.render({}))
        merged = self.pr | {"merged": True, "merged_at": "now", "merge_commit_sha": self.head}
        files = [{"filename": PATH, "status": "added", "sha": blob(self.good[1])}]
        with patch(
            "validation.catalogue.download", side_effect=[encoded([merged]), encoded(merged), encoded(files)]
        ):
            self.assertTrue(catalogue.publish())
            self.assertEqual(catalogue.publish(), [])
        self.assertEqual(json.loads(catalogue.CATALOGUE.read_bytes())["games"], [self.game.entry])

    def test_listing_edit_reuses_only_published_evidence(self):
        game = self.game.entry
        checks = {}
        warnings = catalogue.verify(game, None, AUTHOR, checks=checks)
        snapshot = catalogue.render({"123": game}, {"123": checks})
        published = tree(None, {"catalogue.json": ("100644", snapshot)})
        git("update-ref", "refs/remotes/origin/published", published)
        git("update-ref", "refs/heads/main", self.head)
        Path(PATH).write_bytes(self.good[1])
        edited = tree(self.head, {PATH: ("100644", encoded(dict(game, title="Changed")))})
        git("update-ref", "refs/pull/17/head", edited)
        self.pr["base"]["sha"] = self.head
        self.pr["head"]["sha"] = edited
        with patch("validation.verify.smoke", return_value=["New result"]) as probe:
            self.assertEqual(catalogue.check_pr(self.pr), warnings)
            probe.assert_not_called()
            git("update-ref", "-d", "refs/remotes/origin/published")
            self.assertEqual(catalogue.check_pr(self.pr), ["New result"])
            probe.assert_called_once()

    def test_update_checks_again_after_merge_and_can_retry(self):
        old = catalogue.render({"123": self.game.entry})
        catalogue.CATALOGUE.write_bytes(old)
        git("update-ref", "refs/heads/main", self.head)
        Path(PATH).write_bytes(self.good[1])
        binary = self.game.files["build/game.gbc"] = rom(kind=25, banks=1)
        self.game.card["romSha256"] = self.game.entry["rom"]["sha256"] = hashlib.sha256(binary).hexdigest()
        self.game.card["gameVersion"] = self.game.entry["version"] = "1.1.0"
        self.game.pin("b" * 40)
        listing = encoded(self.game.entry)
        commit = tree(self.head, {PATH: ("100644", listing)})
        self.pr["base"]["sha"] = self.head
        self.pr["head"]["sha"] = commit
        git("update-ref", "refs/pull/17/head", commit)
        self.assertTrue(catalogue.check_pr(self.pr))
        git("update-ref", "refs/heads/main", commit)
        Path(PATH).write_bytes(listing)
        merged = self.pr | {"merged": True, "merged_at": "now", "merge_commit_sha": commit}
        files = [{"filename": PATH, "status": "modified", "sha": blob(listing)}]
        responses = [encoded([merged]), encoded(merged), encoded(files)]
        with patch("validation.catalogue.download", side_effect=responses * 2):
            url = next(key for key in self.game.urls if key.endswith("b" * 40 + "/build/game.gbc"))
            with patch.dict(self.game.urls, {url: binary[::-1]}), self.assertRaisesRegex(Block, "Git blob"):
                catalogue.publish()
            self.assertEqual(catalogue.CATALOGUE.read_bytes(), old)
            self.assertTrue(catalogue.publish())
        snapshot = json.loads(catalogue.CATALOGUE.read_bytes())
        self.assertEqual(snapshot["games"], [self.game.entry])
        self.assertIn(
            "Review startup",
            json.loads(catalogue.EVIDENCE.read_bytes())["checksV1"]["123"]["build/game.gbc"][0],
        )

    def test_squash_provenance_and_deleted_fork(self):
        deleted = self.pr | {"head": dict(self.pr["head"], repo=None)}
        with self.assertRaises(Block):
            catalogue.creator(deleted)
        self.assertEqual(catalogue.creator(deleted, merged=True), AUTHOR)
        for owner in (dict(AUTHOR, login="other"), dict(AUTHOR, type="Organization")):
            with self.assertRaises(Block):
                catalogue.creator(self.pr | {"head": {"repo": {"fork": True, "owner": owner}}}, merged=True)
        with patch("validation.catalogue.download") as read:
            git("update-ref", "refs/heads/main", self.head)
            with self.assertRaisesRegex(Block, "merged commit"):
                catalogue.merged_creator(dict(self.game.entry, title="Replaced"))
            extra = tree(self.base, {PATH: self.good, "run.sh": self.good})
            git("update-ref", "refs/heads/main", extra)
            with self.assertRaisesRegex(Block, "Only one"):
                catalogue.merged_creator(self.game.entry)
            read.assert_not_called()

    def test_quarantined_merge_does_not_block_an_independent_game(self):
        first = self.game.entry
        second = dict(first, id="9", repository="pixelbrook/another")
        Path(PATH).write_bytes(self.good[1])
        Path("games/9.json").write_bytes(encoded(second))
        original = catalogue.render({})
        catalogue.CATALOGUE.write_bytes(original)
        with (
            patch("validation.catalogue.merged_creator", return_value=AUTHOR),
            patch("validation.catalogue.verify", side_effect=[[], Block("bad"), []]),
        ):
            self.assertIn("123 quarantined", catalogue.publish()[0])
            self.assertEqual(json.loads(catalogue.CATALOGUE.read_bytes())["games"], [second])
            self.assertEqual(catalogue.publish(), [])
        self.assertEqual(json.loads(catalogue.CATALOGUE.read_bytes())["games"], [second, first])

    def test_bad_update_keeps_prior_version_and_matching_evidence(self):
        first = self.game.entry
        second = dict(first, id="9", repository="pixelbrook/another")
        Path(PATH).write_bytes(encoded(dict(first, title="Updated")))
        Path("games/9.json").write_bytes(encoded(second))
        saved = {"123": {"cover.png": True}}
        catalogue.CATALOGUE.write_bytes(catalogue.render({"123": first}, saved))
        with (
            patch("validation.catalogue.merged_creator", return_value=AUTHOR),
            patch("validation.catalogue.verify", side_effect=[[], Block("bad")]),
        ):
            catalogue.publish()
        public = catalogue.CATALOGUE.read_bytes()
        self.assertEqual(json.loads(public), {"format": 1, "games": [second, first]})
        raw = catalogue.EVIDENCE.read_bytes()
        with patch("validation.catalogue.git", return_value=raw):
            self.assertEqual(catalogue.evidence(public, {})["123"], saved["123"])
            self.assertEqual(catalogue.evidence(public + b" ", {}), {})

    def test_large_catalogue_and_version_contract(self):
        game = self.game.entry
        games = {
            str(2000000000 + i): dict(
                game, id=str(2000000000 + i), repository=f"Pilot/game-{i}", description="X" * 400
            )
            for i in range(10000)
        }
        public = catalogue.render(games)
        self.assertGreater(len(public), 8 << 20)
        self.assertEqual(len(json.loads(public)["games"]), 10000)
        with self.assertRaises(Block):
            catalogue.listing(encoded(dict(game, version="01.2.3")), game["id"])

    def test_refuses_unreviewed_merge_blob(self):
        git("update-ref", "refs/heads/main", self.head)
        Path(PATH).write_bytes(self.good[1])
        original = catalogue.render({})
        catalogue.CATALOGUE.write_bytes(original)
        merged = self.pr | {"merged": True, "merged_at": "now", "merge_commit_sha": self.head}
        files = [{"filename": PATH, "status": "added", "sha": "d" * 40}]
        with (
            patch(
                "validation.catalogue.download",
                side_effect=[encoded([merged]), encoded(merged), encoded(files)],
            ),
            self.assertRaisesRegex(Block, "reviewed file"),
        ):
            catalogue.publish()
        self.assertEqual(catalogue.CATALOGUE.read_bytes(), original)
