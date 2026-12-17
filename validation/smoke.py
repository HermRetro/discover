"""One fresh process per run. The only input from the submitted game is stdin."""

import resource
import shutil
import subprocess
import sys
from pathlib import Path

from .listing import Block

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
    except subprocess.TimeoutExpired:
        return b"timeout"
    return result.stdout if result.returncode == 0 else b"failed"


def smoke(rom):
    warnings = []
    outcome = trial(rom)
    if outcome not in (b"pass", b"static", b"no-video"):
        outcome = trial(rom)
        if outcome not in (b"pass", b"static", b"no-video"):
            raise Block("Two emulator runs failed or exceeded the time limit. Check the ROM and runner.")
        warnings.append("Emulator needed a retry. Review startup manually.")
    if outcome != b"pass":
        warnings.append("No changing picture observed. Review startup manually.")
    return warnings
