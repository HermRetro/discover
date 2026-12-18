# HermRetro Discover

Discover lists Game Boy and Game Boy Color games published with HermRetro. Creators host their own ROMs, covers and screenshots on GitHub. This repository holds versioned listings, their validator and the generated catalogue. Browse the [moderated catalogue](https://discover.hermretro.com/catalogue.json).

## Submit a game

1. Publish a built game from HermRetro to a public repository owned by your personal GitHub account. Choose a cover and one to three screenshots. Confirm that you have permission to distribute the game and its artwork.
2. Submit through HermRetro or open a pull request from your own fork to `HermRetro/discover:main`. Add or edit **only** `games/<id>.json`. Use the game's decimal GitHub repository ID as a string. Keep this ID through repository renames.
3. Read **Verify submission** in the pull request. GitHub may hold a first contribution for a maintainer to approve the check. Fix any errors and push the updated listing to the same branch. A moderator checks the pinned version before approving a squash merge.

### Hosting and removal

Keep the submitted commit public on GitHub. Discover currently fetches the ROM, cover, screenshots and license from that commit. It verifies each ROM and image against its approved hash. Discover caches the catalogue separately. Temporary hosting of game files is disabled.

Deleting the repository or making it private can break downloads immediately. A listing can stay visible until availability checks confirm the problem. Players may still have artwork or downloads on their devices.

To request removal, use **Report** on the game. Once a moderator unlists it, Discover stops serving the listing and its files. Unlisting leaves the public GitHub history and any copies players already downloaded intact.

### Submission rules

- Share only games, music, artwork and source you own or have permission to distribute. Keep required credits and licences.
- Keep the game and its repository safe. Exclude malicious code, credentials, personal data and abusive or illegal content.
- Describe the submitted build accurately. Use screenshots from that build and disclose known problems and significant changes.
- Use **Report** on the game to flag unsafe, misleading or infringing content or request removal. If reporting is unavailable, [open an issue](https://github.com/HermRetro/discover/issues/new) with the game ID and a brief reason. Issues are public. Leave out private information. Moderators may hide a listing during review or take it down.

### Listing format

Use the [listing schema](schemas/game.json). A listing looks like this, with illustrative hashes.

```json
{
  "id": "123456",
  "repository": "pixelbrook/example",
  "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "version": "1.0.0",
  "title": "Example",
  "description": "Find the missing stars.",
  "genre": "Puzzle",
  "rom": {"path": "build/game.gbc", "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
  "cover": {"path": "cover.png", "sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"},
  "screenshots": [
    {"path": "discover/01.png", "sha256": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"}
  ],
  "changelog": ""
}
```

Pin a full Git commit and SHA-256 of each file. Leave earlier commits accessible for identity checks. Keep the same 32-character lowercase hexadecimal HermRetro ID in `game.json`. Its title must be present and its `gameVersion`, `rom` and `romSha256` must match the listing. Formats 1 and 2 are supported. The public title can differ from the project title. Increase the numeric `x.y.z` version when the ROM changes. Listing and artwork changes may retain the version.

Include a regular, non-executable `LICENSE` at the root of the game repository. It must contain nonempty UTF-8 text with no NUL bytes and be at most 64 KiB. The validator reads it from the submitted commit on every check, including listing edits.

Use `build/game.gb` for monochrome games or `build/game.gbc` for colour games. Include an opaque 160×144 `cover.png` with 3–32 colours. Screenshots are opaque 160×144 PNGs in order from `discover/01.png` through `discover/03.png`. Export static non-interlaced images without embedded profiles or text. Each PNG is limited to 512 KiB and the listing and game card to 64 KiB each.

## What the check means

**Errors block submission.** The validator checks the PR author, fork, public repository identity, pinned commit and Git tree. It rejects links, submodules, conflicting names, suspicious paths, common credential patterns and oversized data. The game repository is limited to 5,000 files, 20 MiB per file and 50 MiB total. Including folders, the tree may contain up to 10,000 entries. Paths may contain up to 64 components and 1,024 UTF-8 bytes, with at most 255 bytes per component. It reads only the game card, license and listed assets as file contents. Leave any optional source in the game repository. Validation never builds projects or runs their scripts.

The check compares Git blobs and SHA-256, validates PNG chunks, CRCs, bounded decompression and pixels, and checks cartridge size, logo, header and global checksums, extension, mapper, ROM banks and save RAM. Supported cartridges use ROM only, MBC3 or MBC5, up to 8 MiB. The validator rejects an empty program, an immediate startup loop or an invalid startup instruction when it can identify one before the game initializes. An invalid CPU instruction confirmed by two independent emulator runs also blocks submission.

**Warnings need human review.** Single-colour or duplicate screenshots, extended RAM on some mappers, a successful retry and inconclusive video are warnings. A static opening can be intentional. The emulator samples about ten seconds with generic button input, including a second Start press. Fewer than two changes between nonblank samples prompt review. A blank or unchanging screen alone never blocks a submission. It cannot certify gameplay, ownership of intellectual property, save behaviour or physical hardware compatibility.

Asset reads are anonymous, size limited and pinned to a commit, with redirects disabled. An unchanged path and SHA-256 can reuse an accepted check only if the pinned Git blob still matches. A new commit also triggers a check of the earlier game card. A connection failure or temporary gateway error gets one automatic retry unless GitHub requests a delay. When GitHub is unavailable, a rate limit applies or the emulator cannot finish, verification stays incomplete. Retry after recovery on the same submission. Approval still requires a successful run.

The publisher stores per-game results in the separate `validation-results.json` under `checksV1` on the trusted published branch. These public results contain only ROM review warnings, a cover check marker and screenshot pixel hashes and colour counts. The public API exposes only the listings. A listing edit can reuse these results only from the matching published predecessor and only for unchanged assets. Missing evidence triggers fresh validation. Changed artwork is compared with retained screenshots. Bump the results key when changing the rules for reuse.

## Run locally

Use Python 3.11+, Node.js 24+ and Git on Linux or macOS. No package install is needed.

```sh
python3 -m unittest -v
```

Tests use disposable local Git objects, a generated ROM and PNGs, and mocked public GitHub responses. With a sibling `hermretro-site` checkout, the suite also tests Apex Sprint GP, Starling Patrol and Clover Cup with their real cartridges and artwork. That test skips when the checkout is absent. No test pushes to GitHub. With those assets present, run `python3 -m tests.benchmark` to time new submissions, metadata edits, screenshot replacements and ROM updates using simulated GitHub responses.

The emulator runs in a fresh process with an empty environment, Node permissions, a 64 MiB old-space limit, CPU and wall-clock deadlines, and a 2 GiB Linux address-space limit. The only game input to that process is the ROM on stdin. The WebAssembly core and loader in [validation/vendor](validation/vendor) are copied unchanged from `HermRetro/hermretro-site` at `77e1ff549d421824bd67defef898bcb936789006` under [Binjgb](validation/vendor/binjgb-LICENSE.txt) and [GB Studio](validation/vendor/gb-studio-LICENSE.txt) licences. The validator uses HermRetro's cartridge and cover rules under the [MIT licence](LICENSE). Creators retain the rights to their games.

## Maintainers

Enable Actions on the public repository and allow squash merges. Protect main, prohibit force pushes and require **Verify submission** from GitHub Actions. Restrict merges to trusted maintainers and the moderation integration. Seed the published branch with the empty catalogue. Protect it from force pushes and deletion. The publisher writes only to published and needs no bypass on main. Never give fork workflows write tokens, secrets or self-hosted runners.

The [PR workflow](.github/workflows/verify.yml) uses read-only permissions and checks out the exact base SHA. For fork submissions it reads one regular data blob from the event's head after checking the merge-base diff. It rejects concurrent changes to the same listing. A pull request can propose workflow changes, so the moderation integration must independently enforce a single listing file and the expected workflow, author and head SHA before merging. Never approve a submission solely by its check name.

For validator maintenance, open a PR from a branch in this repository as a maintainer or administrator. The same required check verifies the author's GitHub ID and role, fetches the exact PR head and allows changes only in `validation/`, `tests/`, `README.md` and the verification and publication workflows. It runs the validator suite without passing the permission lookup token to the tests. A change to any listing fails this path, including a deletion or rename. Review workflow edits before merging. Keep game submissions on forks.

The [publisher](.github/workflows/publish.yml) runs on trusted main. A serialized run checks out the latest main after taking its slot and finds all pending changes relative to `catalogue.json`. For each changed game it checks the merged PR, exact file blob, creator and assets again before writing any output. It orders games by numeric ID and publishes `catalogue.json` and its digest-bound `validation-results.json` in the same commit through a normal fast-forward push to the published branch. A newer merge leaves the next run to reconcile the complete snapshot. No-op runs write nothing. A failed asset or creator verification quarantines that listing and retains its previous approved version. A missing proof of merge or structural error stops publication. If nothing can advance, the run fails. After a transient failure, rerun **Publish catalogue** on main. The publication command `python3 -m validation.catalogue publish` can also generate the file locally after restoring the last published index with `git show origin/published:catalogue.json > catalogue.json` from a full, trusted merged history without pushing.

The public service filters the generated catalogue for moderation and serves verified assets at `https://discover.hermretro.com/assets/<id>/<sha256>`. Public availability depends on the creator keeping the pinned GitHub files accessible.
