"""Anonymous public GitHub reads. Do not follow redirects or use checkout credentials."""

import hashlib
import http.client
import re
import unicodedata
import urllib.error
import urllib.request

from .listing import MAX_JSON, Block, Unavailable, parse, require, scan


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": "HermRetro-Discover"})
    for attempt in range(2):
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=12) as response:
                require(response.status == 200, "Expected an anonymous GitHub download.")
                data = response.read(limit + 1)
            break
        except urllib.error.HTTPError as error:
            error.close()
            if attempt or error.code not in (502, 503, 504) or (error.headers or {}).get("Retry-After"):
                if error.code in (403, 408, 429) or 500 <= error.code < 600:
                    raise Unavailable(f"GitHub returned HTTP {error.code}.") from error
                raise Block(
                    f"Public GitHub read failed (HTTP {error.code}). Check availability or retry."
                ) from error
        except (OSError, http.client.HTTPException) as error:
            if attempt:
                raise Unavailable("GitHub is unreachable.") from error
    require(0 < len(data) <= limit, "GitHub file missing or too large.")
    return data


def files(tree):
    require(tree.get("truncated") is False, "Incomplete GitHub tree.")
    entries = tree["tree"]
    require(isinstance(entries, list) and len(entries) <= 10000, "Game exceeds 10,000 tree entries.")
    result = {}
    seen = set()
    names = {}
    total = 0
    for item in entries:
        path = item["path"]
        require(
            isinstance(path, str)
            and len(path.encode()) <= 1024
            and path.count("/") < 64
            and not re.match("[A-Za-z]:/", path)
            and not re.search(r"[\\\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", path),
            "Unsafe or oversized path in game.",
        )
        require(path not in seen, "Duplicate path in game.")
        seen.add(path)
        directory = item["type"] == "tree"
        # Check parent spellings too, even when two folders have no filenames in common.
        parent = names
        parts = path.split("/")
        for depth, part in enumerate(parts, 1):
            key = unicodedata.normalize("NFC", part).casefold()
            require(key not in ("", ".", "..", ".git") and len(part.encode()) <= 255, "Unsafe path in game.")
            is_dir = directory or depth < len(parts)
            spelling, children = parent.setdefault(key, (part, {} if is_dir else None))
            require(spelling == part and is_dir == (children is not None), "Game paths collide on macOS.")
            parent = children
        require(re.fullmatch("[0-9a-f]{40}", item["sha"]), "Invalid Git object ID.")
        if directory:
            require(item["mode"] == "040000", "Invalid Git directory.")
            continue
        require(
            item["type"] == "blob" and item["mode"] in ("100644", "100755"),
            "Remove links, submodules and special files.",
        )
        require(
            type(item["size"]) is int and 0 <= item["size"] <= 20 << 20, "Invalid file size or above 20 MiB."
        )
        total += item["size"]
        require(total <= 50 << 20 and len(result) < 5000, "Game exceeds 50 MiB or 5,000 files.")
        result[path] = item
    return result


def personal(user):
    return (
        isinstance(user, dict)
        and user.get("type") == "User"
        and type(user.get("id")) is int
        and user["id"] > 0
        and isinstance(user.get("login"), str)
        and user["login"].isascii()
    )


def same_user(left, right):
    return (
        personal(left)
        and personal(right)
        and left["id"] == right["id"]
        and left["login"].lower() == right["login"].lower()
    )


def verify_owner(game, author):
    repo = parse(download(f"https://api.github.com/repositories/{game['id']}", MAX_JSON))
    owner = repo["owner"]
    require(
        repo.get("private") is False
        and type(repo["id"]) is int
        and str(repo["id"]) == game["id"]
        and repo["full_name"].lower() == game["repository"].lower(),
        "Public repository identity mismatch.",
    )
    require(
        same_user(owner, author) and owner["login"].lower() == game["repository"].split("/")[0].lower(),
        "Submit from the account owning the game repository.",
    )


class Revision:
    def __init__(self, repo, sha):
        require(re.fullmatch("[0-9a-f]{40}", sha), "Invalid Git commit.")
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
        size = self.files[path]["size"]
        data = download(self.raw + path, size)
        digest = hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False)
        require(
            len(data) == size and digest.hexdigest() == expected, f"{path} differs from its pinned Git blob."
        )
        scan(data)
        return data
