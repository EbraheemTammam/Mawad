"""Build the desktop app into a single executable.

    uv run build.py

Output: dist/Work Ledger.exe (on Windows). The database is not bundled: the
app creates/uses db.sqlite3 next to the executable, so an existing
dist/db.sqlite3 is kept across rebuilds.

Extra PyInstaller options can be appended, e.g. `uv run build.py --log-level WARN`.
"""

import os
import sys
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent
APP_NAME = "Work Ledger"


def data(src: str, dest: str) -> str:
    return f"--add-data={ROOT / src}{os.pathsep}{dest}"


def main() -> None:
    args = [
        str(ROOT / "main.py"),
        f"--name={APP_NAME}",
        "--onefile",
        "--windowed",  # no console window
        "--noconfirm",
        "--clean",
        f"--icon={ROOT / 'favicon.ico'}",
        data("templates", "templates"),
        data("static", "static"),
        data("pyproject.toml", "."),  # app version
        f"--distpath={ROOT / 'dist'}",
        f"--workpath={ROOT / 'build'}",
        f"--specpath={ROOT / 'build'}",  # keep the generated .spec out of the repo root
        *sys.argv[1:],
    ]
    PyInstaller.__main__.run(args)


if __name__ == "__main__":
    main()
