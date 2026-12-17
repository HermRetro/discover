"""Anonymous public GitHub reads. Do not follow redirects or use checkout credentials."""

import hashlib
import http.client
import re
import unicodedata
import urllib.error
import urllib.request

from .listing import MAX_JSON, Block, parse, require, scan


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": "HermRetro-Discover"})
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=12) as response:
            require(response.status == 200, "Expected an anonymous GitHub download.")
            data = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        error.close()
        raise Block(f"Public GitHub read failed (HTTP {error.code}). Check availability or retry.") from error
    except (OSError, http.client.HTTPException) as error:
        raise Block("GitHub unreachable. Retry the check.") from error
    require(0 < len(data) <= limit, "GitHub file missing or too large.")
    return data


def files(tree):
    require(tree.get("truncated") is False, "Incomplete GitHub tree.")
    result = {}
    seen = set()
    total = 0
    for item in tree["tree"]:
        path = item["path"]
        require(
            all(part not in ("", ".", "..", ".git") for part in path.lower().split("/"))
            and "\\" not in path
            and not any(ord(c) < 32 for c in path),
            "Unsafe path in game.",
        )
        key = unicodedata.normalize("NFC", path).casefold()
        require(key not in seen, "Game paths collide on macOS.")
        seen.add(key)
        if item["type"] == "tree":
            continue
        require(
            item["type"] == "blob" and item["mode"] in ("100644", "100755"),
            "Remove links, submodules and special files.",
        )
        require(0 <= item["size"] <= 20 << 20, "Game contains a file above 20 MiB.")
        total += item["size"]
        require(total <= 50 << 20 and len(result) < 5000, "Game exceeds 50 MiB or 5,000 files.")
        result[path] = item
    return result


def verify_owner(game, author):
    repo = parse(download(f"https://api.github.com/repositories/{game['id']}", MAX_JSON))
    owner = repo["owner"]
    require(
        repo.get("private") is False
        and str(repo["id"]) == game["id"]
        and repo["full_name"].lower() == game["repository"].lower(),
        "Public repository identity mismatch.",
    )
    require(
        owner["type"] == "User"
        and owner["login"].lower() == author["login"].lower()
        and owner["id"] == author["id"],
        "Submit from the account owning the game repository.",
    )


class Revision:
    def __init__(self, repo, sha):
        self.raw = f"https://raw.githubusercontent.com/{repo}/{sha}/"
        api = f"https://api.github.com/repos/{repo}/git/"
        commit = parse(download(api + "commits/" + sha, 1 << 20))
        tree = commit["tree"]["sha"]
        require(commit["sha"] == sha and re.fullmatch("[0-9a-f]{40}", tree), "Unknown Git commit.")
        response = parse(download(api + "trees/" + tree + "?recursive=1", 5 << 20))
        require(response["sha"] == tree, "Git tree mismatch.")
        self.files = files(response)

    def blob(self, path, limit):
        item = self.files.get(path)
        require(
            item and item["mode"] == "100644" and 0 < item["size"] <= limit,
            f"{path} must be a regular, non-executable file within its size limit.",
        )
        return item["sha"]

    def read(self, path, limit):
        expected = self.blob(path, limit)
        data = download(self.raw + path, limit)
        digest = hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False)
        require(digest.hexdigest() == expected, f"{path} differs from its pinned Git blob.")
        scan(data)
        return data
