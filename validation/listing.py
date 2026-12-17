"""Strict JSON and the public listing contract. No submission data in diagnostics."""

import json
import re
from pathlib import Path

SCHEMA = json.loads((Path(__file__).parents[1] / "schemas/game.json").read_bytes())
MAX_JSON = 64 * 1024
SENSITIVE = re.compile(
    rb"gh[pours]_[a-zA-Z0-9._-]{36}|github_pat_[a-zA-Z0-9_]{60}|(?:AKIA|ASIA)[A-Z0-9]{16}"
    rb"|sk-(?:ant-|proj-)?[a-zA-Z0-9_-]{20}|xox[baprs]-[a-zA-Z0-9-]{10}|AIza[\w-]{35}"
    rb"|-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----"
)
HOME = re.compile(rb"(?:(?<![\w.:/-])|\\[nrt])/(?:home|Users)/[^/\s]+/|(?i:[a-z]:\\+users\\+[^\\\s]+\\)")


class Block(ValueError):
    pass


class Unavailable(Block):
    """Keep the PR open without authorizing publication or asking for a rebuild."""

    def __init__(self, reason):
        super().__init__(f"Verification unavailable. {reason} Retry checks later.")


def require(condition, message):
    if not condition:
        raise Block(message)


def scan(data):
    message = "Remove possible credentials or personal paths before sharing."
    require(not SENSITIVE.search(data), message)
    if b"/home/" in data or b"/Users/" in data or b":\\" in data:
        require(not HOME.search(data), message)


def _unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "Duplicate JSON field.")
    return obj


def parse(data):
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
        normalized = json.dumps(obj, allow_nan=False, ensure_ascii=False).encode()
    except Block:
        raise
    except (ValueError, RecursionError) as error:
        raise Block("Invalid UTF-8 JSON.") from error
    require(isinstance(obj, dict), "Expected a JSON object.")
    scan(normalized)
    return obj


def listing(data, game_id):
    require(len(data) <= MAX_JSON, "Listing exceeds 64 KiB.")
    game = parse(data)
    require(game.keys() == set(SCHEMA["required"]), "Use precisely the fields in schemas/game.json.")
    require(game["id"] == game_id, "Filename and repository ID must match.")
    for key, spec in SCHEMA["properties"].items():
        value = game[key]
        if spec.get("type") == "string":
            require(
                isinstance(value, str)
                and spec.get("minLength", 0) <= len(value) <= spec.get("maxLength", MAX_JSON)
                and not re.search(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", value)
                and re.fullmatch(spec.get("pattern", r"[\s\S]*"), value),
                f"Invalid {key}.",
            )
    props = SCHEMA["properties"]
    require(game["genre"] in props["genre"]["enum"], "Unknown genre.")
    shots = game["screenshots"]
    require(isinstance(shots, list) and 1 <= len(shots) <= 3, "Supply one to three screenshots.")
    paths = [props["rom"]["properties"]["path"]["enum"], ["cover.png"]]
    paths += [[f"discover/{n:02}.png"] for n in range(1, len(shots) + 1)]
    for item, allowed in zip([game["rom"], game["cover"], *shots], paths, strict=True):
        require(
            isinstance(item, dict)
            and item.keys() == {"path", "sha256"}
            and item["path"] in allowed
            and isinstance(item["sha256"], str)
            and re.fullmatch("[0-9a-f]{64}", item["sha256"]),
            f"Invalid path or SHA-256 for {allowed[0]}.",
        )
    return game


def progression(game, old):
    if old is None:
        return

    # Compare unbounded semver components without converting attacker-controlled integers.
    def version(entry):
        return [(len(x), x) for x in entry["version"].split(".")]

    require(version(game) >= version(old), "Version cannot go backwards.")
    if game["version"] == old["version"]:
        require(game["rom"] == old["rom"], "A ROM change needs a higher version.")
