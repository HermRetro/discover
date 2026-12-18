"""Only trusted main is checked out. A pull request contributes a single data blob."""

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .github import download, personal, same_user
from .listing import MAX_JSON, Block, listing, require
from .verify import verify

REPO = "HermRetro/discover"
GAME = re.compile(r"games/([1-9][0-9]{0,19})\.json")
SHA = re.compile("[0-9a-f]{40}")
CATALOGUE = Path("catalogue.json")
EVIDENCE = Path("validation-results.json")
MAX_CATALOGUE = 16 << 20
MAX_EVIDENCE = 16 << 20
MAX_GAMES = 20000


def git(*args):
    return subprocess.check_output(
        ["git", *args],
        timeout=60,
        stderr=subprocess.DEVNULL,
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
    )


def candidate(base, head):
    require(SHA.fullmatch(base) and SHA.fullmatch(head), "Invalid revision.")
    ancestor = git("merge-base", base, head).decode().strip()
    changes = git("diff-tree", "--no-renames", "--name-only", "-r", "-z", ancestor, head)
    match = re.fullmatch(GAME.pattern + "\0", changes.decode("utf-8", "replace"))
    require(match, "Only one games/<repository ID>.json may be added or updated.")
    path = match[0][:-1]
    require(
        git("ls-tree", base, "--", path) == git("ls-tree", ancestor, "--", path),
        "This listing changed on main. Update your branch.",
    )
    require(
        git("ls-tree", head, "--", path).startswith(b"100644 blob "), "Listing must be a plain JSON file."
    )
    name = head + ":" + path
    require(int(git("cat-file", "-s", name)) <= MAX_JSON, "Listing exceeds 64 KiB.")
    return listing(git("cat-file", "blob", name), match[1])


def creator(pr, *, merged=False):
    author = pr["user"]
    fork = pr["head"]["repo"]
    require(
        pr["base"]["ref"] == "main"
        and pr["base"]["repo"]["full_name"] == REPO
        and personal(author)
        and (
            (merged and fork is None) or (fork and fork["fork"] is True and same_user(fork["owner"], author))
        ),
        "Submit to main from your own fork.",
    )
    return author


def read_games():
    games = {}
    directory = Path("games")
    require(not directory.is_symlink() and directory.is_dir(), "Invalid games directory.")
    for path in directory.iterdir():
        if path.name == ".gitkeep":
            continue
        match = GAME.fullmatch(path.as_posix())
        require(
            match and not path.is_symlink() and path.is_file() and path.stat().st_size <= MAX_JSON,
            "Invalid games directory.",
        )
        games[match[1]] = listing(path.read_bytes(), match[1])
    return games


def render(games, checks=None):
    require(len(games) <= MAX_GAMES, "Too many listings.")
    entries = [games[key] for key in sorted(games, key=int)]
    require(len({g["repository"].lower() for g in entries}) == len(entries), "Duplicate game repository.")
    body = {"format": 1, "games": entries}
    if checks:
        body["checksV1"] = checks
    data = (json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    require(len(data) <= MAX_CATALOGUE, "Catalogue exceeds the delivery limit.")
    return data


def render_evidence(public, checks):
    body = {"catalogue": hashlib.sha256(public).hexdigest(), "checksV1": checks}
    result = (json.dumps(body, sort_keys=True, separators=(",", ":")) + "\n").encode()
    require(len(result) <= MAX_EVIDENCE, "Validation results exceed the delivery limit.")
    return result


def evidence(public, snapshot):
    # Only the protected branch may supply reusable evidence. A legacy snapshot
    # embeds it. Missing or mismatched evidence forces fresh validation.
    if "checksV1" in snapshot:
        return snapshot["checksV1"]
    try:
        raw = git("show", "refs/remotes/origin/published:validation-results.json")
    except subprocess.CalledProcessError:
        return {}
    require(len(raw) <= MAX_EVIDENCE, "Oversized validation results.")
    data = json.loads(raw)
    if data.get("catalogue") != hashlib.sha256(public).hexdigest():
        return {}
    return data.get("checksV1", {})


def check_pr(pr):
    author = creator(pr)
    base, head = pr["base"]["sha"], pr["head"]["sha"]
    require(type(pr["number"]) is int and pr["changed_files"] == 1, "Expected a single changed file.")
    require(git("rev-parse", "HEAD").decode().strip() == base, "Unexpected validator revision.")
    git("fetch", "--no-tags", "--filter=blob:limit=65537", "origin", f"refs/pull/{pr['number']}/head")
    require(
        git("rev-parse", "FETCH_HEAD").decode().strip() == head, "Submission changed during verification."
    )
    game = candidate(base, head)
    games = read_games()
    old = games.get(game["id"])
    games[game["id"]] = game
    # Never accept validation results from a fork. An unpublished predecessor
    # or a legacy catalogue without evidence requires a fresh check.
    try:
        public = git("show", "refs/remotes/origin/published:catalogue.json")
        snapshot = json.loads(public)
    except subprocess.CalledProcessError:
        snapshot = {}
    saved = evidence(public, snapshot) if snapshot else {}
    checks = saved.get(game["id"], {}) if old and old in snapshot.get("games", []) else {}
    warnings = verify(game, old, author, checks=checks)
    render_evidence(render(games), {**saved, game["id"]: checks})
    return warnings


def merged_creator(game):
    # Each listing must come from a single-file squash merge into main.
    path = f"games/{game['id']}.json"
    commit = git("log", "-1", "--first-parent", "--format=%H", "--", path).decode().strip()
    require(SHA.fullmatch(commit), "Missing listing history.")
    parents = git("rev-list", "--parents", "-n", "1", commit).decode().split()
    require(len(parents) == 2, "Expected a squash merge.")
    require(candidate(parents[1], commit) == game, "Listing differs from the merged commit.")
    endpoint = f"https://api.github.com/repos/{REPO}/"
    pulls = json.loads(download(endpoint + f"commits/{commit}/pulls", 2 << 20))
    merged = [pr for pr in pulls if pr["merged_at"] and pr["merge_commit_sha"] == commit]
    require(len(merged) == 1, "Expected one merged submission for the listing.")
    number = merged[0]["number"]
    require(type(number) is int and number > 0, "Invalid merged submission number.")
    pr = json.loads(download(endpoint + f"pulls/{number}", 1 << 20))
    require(
        pr["number"] == number
        and pr["merged"] is True
        and pr["merge_commit_sha"] == commit
        and pr["changed_files"] == 1,
        "Missing single-listing merge provenance.",
    )
    author = creator(pr, merged=True)
    changed = json.loads(download(endpoint + f"pulls/{number}/files?per_page=2", 1 << 20))
    require(
        len(changed) == 1
        and changed[0]["filename"] == path
        and changed[0]["status"] in ("added", "modified")
        and changed[0]["sha"] == git("rev-parse", "HEAD:" + path).decode().strip(),
        "Merged listing differs from the reviewed file.",
    )
    return author


def publish():
    games = read_games()
    require(
        not CATALOGUE.is_symlink() and CATALOGUE.is_file() and CATALOGUE.stat().st_size <= MAX_CATALOGUE,
        "Expected a regular catalogue within the delivery limit.",
    )
    previous = CATALOGUE.read_bytes()
    snapshot = json.loads(previous)
    old = {game["id"]: game for game in snapshot["games"]}
    require(
        type(snapshot["format"]) is int and snapshot["format"] == 1 and len(old) == len(snapshot["games"]),
        "Invalid previous catalogue.",
    )
    saved = evidence(previous, snapshot)
    checks = {key: value for key, value in saved.items() if key in old and key in games}
    accepted = {}
    failures = []
    warnings = []
    for key, game in sorted(games.items(), key=lambda item: int(item[0])):
        prior = old.get(key)
        if prior != game:
            # Structural errors and invalid merge provenance stop the entire run.
            # Isolate failures only after identifying the reviewed listing.
            author = merged_creator(game)
            results = dict(checks.get(key, {}))
            try:
                warnings.extend(verify(game, prior, author, checks=results))
            except Block as error:
                failures.append((key, error))
                if prior:
                    accepted[key] = prior
                continue
            checks[key] = results
        accepted[key] = game
    if failures:
        for key, _ in failures:
            warnings.append(f"Game {key} quarantined. Retry publication after verification recovers.")
        if accepted == old:
            raise failures[0][1]
    output = render(accepted)
    EVIDENCE.write_bytes(render_evidence(output, checks))
    if output != previous:
        CATALOGUE.write_bytes(output)
    else:
        print("Catalogue already current.")
    return warnings


def main():
    try:
        if sys.argv[1:] == ["verify"]:
            warnings = check_pr(
                json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["pull_request"]
            )
        elif sys.argv[1:] == ["publish"]:
            warnings = publish()
        else:
            raise SystemExit("Use verify or publish.")
    except Block as error:
        print(f"::error::{error}")
        return 1
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RecursionError,
    ):
        print("::error::Cannot read the pinned submission or GitHub response. Check the revision and retry.")
        return 1
    for warning in warnings:
        print(f"::warning::{warning}")
    print("Passed with review warnings." if warnings else "Passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
