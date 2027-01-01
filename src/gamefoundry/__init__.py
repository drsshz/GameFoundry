import subprocess
import sys
from pathlib import Path


def run_pacman() -> int:
    root = Path(__file__).resolve().parents[2]
    engine = root / "vendor/pacman"

    return subprocess.call(
        [sys.executable, "pacman.py", *sys.argv[1:]],
        cwd=engine,
    )
