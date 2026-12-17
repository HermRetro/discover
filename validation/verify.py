"""Validation shared by submission and main publication."""

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor

from .github import Revision, verify_owner
from .listing import MAX_JSON, parse, progression, require
from .png import MAX_IMAGE, image
from .rom import MAX_ROM, cartridge
from .smoke import smoke


def card(revision, game):
    data = parse(revision.read("game.json", MAX_JSON))
    form = data.get("format", 1)
    require(type(form) is int and form in (1, 2), "Unsupported game.json format.")
    require(
        isinstance(data.get("title"), str)
        and data["title"].strip()
        and isinstance(data.get("id"), str)
        and re.fullmatch("[0-9a-f]{32}", data["id"]),
        "Missing title or invalid HermRetro game ID.",
    )
    require(
        data.get("gameVersion") == game["version"]
        and data.get("romAvailable", True) is True
        and data.get("rom") == game["rom"]["path"]
        and data.get("romSha256") == game["rom"]["sha256"],
        "game.json must match the submitted version, ROM path and SHA-256.",
    )
    return data["id"]


def revisions(game, old):
    def load(entry):
        # Repository IDs survive renames. Use today's verified name for both pins.
        revision = Revision(game["repository"], entry["commit"])
        return revision, card(revision, entry)

    if not old or game["commit"] == old["commit"]:
        require(not old or game["version"] == old["version"], "A version change needs a new commit.")
        current, _ = load(game)
        return current, current
    with ThreadPoolExecutor(max_workers=2) as pool:
        (current, identity), (prior, earlier) = pool.map(load, (game, old))
    require(earlier == identity, "The HermRetro game ID changed.")
    return current, prior


def assets(game):
    return [game["rom"], game["cover"], *game["screenshots"]]


def verify(game, old, author):
    progression(game, old)
    verify_owner(game, author)
    current, prior = revisions(game, old)
    previous = {item["path"]: item for item in assets(old)} if old else {}
    pending = {}
    for item in assets(game):
        path = item["path"]
        limit = MAX_ROM if item == game["rom"] else MAX_IMAGE
        blob = current.blob(path, limit)
        if previous.get(path) == item and prior.blob(path, limit) == blob:
            require(current.files[path]["size"] == prior.files[path]["size"], "Git blob size mismatch.")
            continue
        pending[path] = (limit, item["sha256"])

    def check(path):
        limit, digest = pending[path]
        data = current.read(path, limit)
        require(hashlib.sha256(data).hexdigest() == digest, f"SHA-256 mismatch for {path}.")
        return data

    if len(pending) > 1:
        with ThreadPoolExecutor(max_workers=len(pending)) as pool:
            checked = dict(zip(pending, pool.map(check, pending), strict=True))
    else:
        checked = {path: check(path) for path in pending}
    rom, cover, *shots = (checked.get(item["path"]) for item in assets(game))
    warnings = []
    if cover:
        image(cover, True)
    pixels = set()
    for shot in shots:
        if shot:
            rgb, colours = image(shot, False)
            if colours == 1:
                warnings.append("Single-colour screenshot. Check the selected frame.")
            pixels.add(rgb)
    if len(pixels) != sum(bool(x) for x in shots) or len({x["sha256"] for x in game["screenshots"]}) < len(
        shots
    ):
        warnings.append("Repeated screenshots. Review the selection.")
    if rom:
        warnings.extend(cartridge(rom, game["rom"]["path"]))
        warnings.extend(smoke(rom))
    elif old:
        print("ROM matches the approved Git blob and SHA-256. Reusing its emulator check.")
    return warnings
