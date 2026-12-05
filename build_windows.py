"""Build the Windows executable from WSL, without opening Windows.

    python3 build_windows.py              # -> dist/Work Ledger.exe
    python3 build_windows.py --with-db    # also dist/client/ = exe + a safe copy of db.sqlite3

WSL can run Windows programs, so this script:

1. copies the source to a Windows folder (%LOCALAPPDATA%\\WorkLedgerBuild\\src) -
   PyInstaller is unreliable on \\\\wsl$ paths;
2. creates a Windows virtualenv there with the Windows Python and installs the exact
   versions pinned in uv.lock (exported with hashes; skipped when nothing changed);
3. runs build.py with that Python and copies the .exe back into dist/.

Needs: Python >= 3.11 installed on Windows (`py`/`python` on the Windows PATH) and `uv` in WSL.
Only the standard library is used here, so plain `python3` works.
"""

import argparse
import hashlib
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_NAME = "Work Ledger"
POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
# Copied to Windows; everything else (venvs, databases, builds, caches) stays here.
SOURCES = ["main.py", "build.py", "settings.py", "database.py", "templating.py", "charts.py",
           "pyproject.toml", "favicon.ico", "attendance", "transport", "pricing", "system", "templates", "static"]


def step(message: str) -> None:
    print(f"\n==> {message}", flush=True)


def powershell(command: str) -> str:
    result = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", command],
                            capture_output=True, text=True, cwd="/mnt/c")
    if result.returncode:
        sys.exit(f"PowerShell failed: {result.stderr.strip()}")
    return result.stdout.strip()


def to_wsl(windows_path: str) -> Path:
    return Path(subprocess.run(["wslpath", "-u", windows_path], capture_output=True, text=True, check=True).stdout.strip())


def to_windows(path: Path) -> str:
    return subprocess.run(["wslpath", "-w", str(path)], capture_output=True, text=True, check=True).stdout.strip()


def find_windows_python() -> Path:
    for name in ("py", "python"):
        found = powershell(f"(Get-Command {name} -ErrorAction SilentlyContinue).Source")
        if found:
            if name == "py":  # the launcher: ask it for the real interpreter
                found = powershell("py -3 -c 'import sys; print(sys.executable)'")
            return to_wsl(found)
    sys.exit("Python is not installed on Windows. Install it (e.g. `winget install Python.Python.3.13`) and rerun.")


def run_windows(exe: Path, *args: str, cwd: Path) -> None:
    # Interop translates the cwd; arguments must already be Windows paths.
    subprocess.run([str(exe), *args], cwd=cwd, check=True)


def sync_sources(dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    for name in SOURCES:
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(src, dest / name, ignore=ignore)
        else:
            shutil.copy2(src, dest / name)


def install_requirements(work: Path, python: Path) -> Path:
    venv = work / "venv"
    venv_python = venv / "Scripts" / "python.exe"
    if not venv_python.exists():
        step("Creating the Windows virtualenv")
        run_windows(python, "-m", "venv", to_windows(venv), cwd=work)
    requirements = subprocess.run(
        ["uv", "export", "--frozen", "--group", "dev", "--no-emit-project", "--no-header"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout
    stamp = venv / "requirements.sha256"
    digest = hashlib.sha256(requirements.encode()).hexdigest()
    if stamp.exists() and stamp.read_text() == digest:
        print("Dependencies unchanged.")
        return venv_python
    step("Installing the locked dependencies on Windows")
    (work / "requirements.txt").write_text(requirements)
    run_windows(venv_python, "-m", "pip", "install", "--disable-pip-version-check", "--quiet",
                "--require-hashes", "-r", "requirements.txt", cwd=work)
    stamp.write_text(digest)
    return venv_python


def copy_database(dest: Path) -> None:
    """Consistent snapshot via the SQLite backup API (safe even while the app is open)."""
    source = ROOT / "db.sqlite3"
    if not source.exists():
        sys.exit("db.sqlite3 not found next to this script.")
    dest.unlink(missing_ok=True)
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src, sqlite3.connect(dest) as out:
        src.backup(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--with-db", action="store_true", help="also create dist/client/ with the exe and a copy of db.sqlite3")
    args = parser.parse_args()

    if not Path(POWERSHELL).exists():
        sys.exit("Windows is not reachable from here (run this inside WSL).")
    work = to_wsl(powershell("$env:LOCALAPPDATA")) / "WorkLedgerBuild"
    python = find_windows_python()
    print(f"Windows Python: {to_windows(python)}\nBuild folder:   {to_windows(work)}")

    step("Copying the source to Windows")
    src = work / "src"
    sync_sources(src)
    venv_python = install_requirements(work, python)

    step("Building the executable (PyInstaller, ~1-2 minutes)")
    run_windows(venv_python, "build.py", "--log-level", "ERROR", cwd=src)
    built = src / "dist" / f"{APP_NAME}.exe"
    if not built.exists():
        sys.exit("Build finished but the .exe was not found.")

    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    exe = dist / built.name
    shutil.copy2(built, exe)
    print(f"\nBuilt: {exe.relative_to(ROOT)} ({exe.stat().st_size / 1e6:.1f} MB)")

    if args.with_db:
        client = dist / "client"
        client.mkdir(exist_ok=True)
        shutil.copy2(exe, client / exe.name)
        copy_database(client / "db.sqlite3")
        print(f"Client folder: {client.relative_to(ROOT)}/ (copy both files to the client's PC, same folder)")


if __name__ == "__main__":
    main()
