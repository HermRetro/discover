"""One fresh process per run. The only input from the submitted game is stdin."""

import resource
import shutil
import subprocess
import sys
from pathlib import Path

from .listing import Block, Unavailable

HERE = Path(__file__).resolve().parent


def limits():
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
    resource.setrlimit(resource.RLIMIT_CPU, (5, 6))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))


def trial(rom):
    command = [
        shutil.which("node") or "node",
        "--permission",
        "--disable-wasm-trap-handler",
        "--max-old-space-size=64",
        "--disallow-code-generation-from-strings",
        f"--allow-fs-read={HERE / 'vendor'}",
        str(HERE / "smoke.cjs"),
    ]
    try:
        result = subprocess.run(
            command,
            input=rom,
            check=False,
            cwd=HERE,
            env={},
            preexec_fn=limits,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=8,
        )
    except OSError as error:
        raise Unavailable("Cannot start the emulator.") from error
    except subprocess.TimeoutExpired:
        return b"timeout"
    return result.stdout if result.returncode == 0 else b"failed"


def smoke(rom):
    warnings = []
    valid = (b"pass", b"static", b"limited", b"no-video")
    outcome = trial(rom)
    if outcome not in valid:
        first, outcome = outcome, trial(rom)
        if first == outcome == b"invalid":
            raise Block("Two emulator runs encountered an invalid instruction. Check the build.")
        if outcome not in valid:
            raise Unavailable("The emulator did not complete.")
        warnings.append("Emulator needed a retry. Review startup manually.")
    if outcome != b"pass":
        warnings.append("Limited screen changes. Review startup manually.")
    return warnings
