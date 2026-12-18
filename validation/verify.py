"""Validation shared by submission and main publication."""

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor

from .github import Revision, verify_owner
from .listing import MAX_JSON, Block, parse, progression, require
from .png import MAX_IMAGE, image
from .rom import MAX_ROM, cartridge
from .smoke import smoke


MAX_LICENSE = 64 * 1024


def check_license(revision):
    data = revision.read("LICENSE", MAX_LICENSE)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise Block("LICENSE must be UTF-8 text.") from error
    require(text.strip() and "\0" not in text, "LICENSE must contain text without NUL bytes.")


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


def assets(game):
    return [game["rom"], game["cover"], *game["screenshots"]]


def read_assets(game, old, checks):
    """Read the cards alongside changed assets, only after checking repository ownership."""
    same = not old or game["commit"] == old["commit"]
    require(not old or not same or game["version"] == old["version"], "A version change needs a new commit.")
    previous = {item["path"]: item for item in assets(old)} if old else {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        # Repository IDs survive renames. Use today's verified name for both pins.
        prior = None if same else pool.submit(Revision, game["repository"], old["commit"])
        current = Revision(game["repository"], game["commit"])
        identity = pool.submit(card, current, game)
        notice = pool.submit(check_license, current)
        earlier = prior.result() if prior else current
        prior_id = pool.submit(card, earlier, old) if prior else None
        pending = {}
        for item in assets(game):
            path = item["path"]
            limit = MAX_ROM if item == game["rom"] else MAX_IMAGE
            blob = current.blob(path, limit)
            if previous.get(path) == item and path in checks and earlier.blob(path, limit) == blob:
                require(current.files[path]["size"] == earlier.files[path]["size"], "Git blob size mismatch.")
                continue
            pending[path] = pool.submit(current.read, path, limit)
        current_id = identity.result()
        notice.result()
        if prior_id:
            require(current_id == prior_id.result(), "The HermRetro game ID changed.")
        checked = {}
        for item in assets(game):
            path = item["path"]
            if path in pending:
                data = pending[path].result()
                require(hashlib.sha256(data).hexdigest() == item["sha256"], f"SHA-256 mismatch for {path}.")
                checked[path] = data
        return checked


def verify(game, old, author, *, checks=None):
    """Update trusted per-path results only after the entire release passes."""
    progression(game, old)
    verify_owner(game, author)
    checked = read_assets(game, old, checks or {})
    results = {}
    if "cover.png" in checked:
        image(checked["cover.png"], True)
    results["cover.png"] = True
    pixels = set()
    warnings = []
    for shot in game["screenshots"]:
        path = shot["path"]
        rgb, colours = image(checked[path], False) if path in checked else checks[path]
        results[path] = [rgb, colours]
        if colours == 1:
            warnings.append("Single-colour screenshot. Check the selected frame.")
        pixels.add(rgb)
    if len(pixels) < len(game["screenshots"]):
        warnings.append("Repeated screenshots. Review the selection.")
    path = game["rom"]["path"]
    if path in checked:
        rom = checked[path]
        results[path] = cartridge(rom, path) + smoke(rom)
    else:
        results[path] = checks[path]
        print("ROM matches the approved Git blob and SHA-256. Reusing its emulator check.")
    warnings.extend(results[path])
    if checks is not None:
        checks.clear()
        checks.update(results)
    return warnings
