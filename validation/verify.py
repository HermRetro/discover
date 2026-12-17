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


def verify(game, old, author):
    progression(game, old)
    verify_owner(game, author)
    current = Revision(game["repository"], game["commit"])
    identity = card(current, game)
    prior = None
    if old:
        prior = current
        if game["commit"] != old["commit"]:
            prior = Revision(game["repository"], old["commit"])
            require(card(prior, old) == identity, "The HermRetro game ID changed.")
        else:
            require(game["version"] == old["version"], "A version change needs a new commit.")

    previous = {item["path"]: item for item in [old["rom"], old["cover"], *old["screenshots"]]} if old else {}

    def check(item):
        path = item["path"]
        limit = MAX_ROM if item == game["rom"] else MAX_IMAGE
        blob = current.blob(path, limit)
        if previous.get(path) == item and prior.blob(path, limit) == blob:
            return None
        data = current.read(path, limit)
        require(hashlib.sha256(data).hexdigest() == item["sha256"], f"SHA-256 mismatch for {path}.")
        return data

    assets = [game["rom"], game["cover"], *game["screenshots"]]
    with ThreadPoolExecutor(max_workers=len(assets)) as pool:
        rom, cover, *shots = pool.map(check, assets)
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
