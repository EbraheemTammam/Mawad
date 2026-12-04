"""Self-update from the configured GitHub repository.

Two modes, picked automatically:

* git     - running from a git checkout (`uv run main.py`): fast-forward to the configured
            branch, run `uv sync` when dependencies changed, then restart.
* release - running as the PyInstaller executable: download the `.exe` attached to the latest
            GitHub release (see .github/workflows/release.yml), swap it in after exit, restart.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import settings
from settings import logger
from transport import repository as repo

GIT_TIMEOUT = 120
HTTP_TIMEOUT = 30
USER_AGENT = "work-ledger-updater"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
SLEEP_1S = "ping -n 2 127.0.0.1 >NUL"  # `timeout` needs a console stdin, which a windowed app lacks


class UpdateError(Exception):
    pass


@dataclass
class Status:
    mode: str | None
    current: str
    latest: str | None = None
    available: bool = False
    changes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- config


def mode() -> str | None:
    if settings.FROZEN:
        return "release"
    if (settings.PROJECT_DIR / ".git").exists() and shutil.which("git"):
        return "git"
    return None


def config() -> tuple[str, str]:
    cfg = repo.get_settings()
    return cfg["update_repo"].strip(), cfg["update_branch"].strip() or "master"


def github_slug(repo_value: str) -> str:
    """'owner/name', 'https://github.com/owner/name(.git)' or 'git@github.com:owner/name.git' -> 'owner/name'."""
    match = re.search(r"github\.com[/:]([^/]+/[^/]+?)(?:\.git)?/?$", repo_value) or re.fullmatch(r"([\w.-]+/[\w.-]+)", repo_value)
    if not match:
        raise UpdateError("صيغة المستودع غير صحيحة؛ اكتبه بالشكل owner/name.")
    return match.group(1)


def git_url(repo_value: str) -> str:
    if "://" in repo_value or "@" in repo_value or os.path.isdir(repo_value):
        return repo_value
    return f"https://github.com/{github_slug(repo_value)}.git"


def version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3]) or (0,)


# --------------------------------------------------------------------------- git mode


def _git(*args: str) -> str:
    try:
        done = subprocess.run(
            ["git", *args], cwd=settings.PROJECT_DIR, capture_output=True, text=True,
            timeout=GIT_TIMEOUT, creationflags=NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise UpdateError("انتهت مهلة الاتصال بالمستودع.") from exc
    if done.returncode:
        raise UpdateError((done.stderr or done.stdout).strip() or f"git {args[0]} failed")
    return done.stdout.strip()


def _git_status() -> Status:
    repo_value, branch = config()
    _git("fetch", "--quiet", git_url(repo_value), branch)
    behind = int(_git("rev-list", "--count", "HEAD..FETCH_HEAD"))
    ahead = int(_git("rev-list", "--count", "FETCH_HEAD..HEAD"))
    status = Status("git", f"{settings.APP_VERSION} ({_git('rev-parse', '--short', 'HEAD')})",
                    latest=_git("rev-parse", "--short", "FETCH_HEAD"), available=behind > 0)
    if behind:
        status.changes = _git("log", "--format=%s", "-n", "20", "HEAD..FETCH_HEAD").splitlines()
    if ahead and behind:
        status.available = False
        status.warnings.append("النسخة المحلية فيها تعديلات غير موجودة في المستودع؛ لا يمكن التحديث تلقائيًا.")
    if _git("status", "--porcelain", "--untracked-files=no"):
        status.warnings.append("توجد ملفات معدّلة محليًا؛ قد يفشل التحديث إذا تعارضت مع التحديث.")
    return status


def _git_apply() -> None:
    status = _git_status()
    if not status.available:
        raise UpdateError("لا يوجد تحديث متاح.")
    before = _git("rev-parse", "HEAD")
    _git("merge", "--ff-only", "FETCH_HEAD")
    changed = _git("diff", "--name-only", before, "HEAD").splitlines()
    if {"pyproject.toml", "uv.lock"} & set(changed):
        uv = shutil.which("uv")
        if not uv:
            raise UpdateError("تم تحديث الكود لكن المكتبات تغيّرت ولم يُعثر على uv؛ شغّل `uv sync` يدويًا.")
        done = subprocess.run([uv, "sync"], cwd=settings.PROJECT_DIR, capture_output=True, text=True,
                              timeout=600, creationflags=NO_WINDOW)
        if done.returncode:
            raise UpdateError(f"فشل تحديث المكتبات: {done.stderr.strip()}")


# --------------------------------------------------------------------------- release mode


def _latest_release() -> dict:
    slug = github_slug(config()[0])
    request = urllib.request.Request(
        f"https://api.github.com/repos/{slug}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("لا توجد إصدارات منشورة في المستودع بعد.") from exc
        raise UpdateError(f"تعذّر الاتصال بـ GitHub ({exc.code}).") from exc
    except OSError as exc:
        raise UpdateError("تعذّر الاتصال بالإنترنت.") from exc


def _exe_asset(release: dict) -> dict:
    asset = next((a for a in release.get("assets", []) if a["name"].lower().endswith(".exe")), None)
    if not asset:
        raise UpdateError("الإصدار الأخير لا يحتوي على ملف تشغيل (.exe).")
    return asset


def _release_status() -> Status:
    release = _latest_release()
    latest = release.get("tag_name", "").lstrip("v")
    status = Status("release", settings.APP_VERSION, latest=latest,
                    available=version_tuple(latest) > version_tuple(settings.APP_VERSION))
    if status.available:
        _exe_asset(release)
        status.changes = [line.strip("-* ").strip() for line in (release.get("body") or "").splitlines() if line.strip()][:20]
    return status


def _release_apply() -> Path:
    release = _latest_release()
    if version_tuple(release.get("tag_name", "")) <= version_tuple(settings.APP_VERSION):
        raise UpdateError("لا يوجد تحديث متاح.")
    asset = _exe_asset(release)
    target = Path(sys.executable).resolve()
    download = target.with_name(target.name + ".new")
    request = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response, open(download, "wb") as out:
            shutil.copyfileobj(response, out)
    except OSError as exc:
        download.unlink(missing_ok=True)
        raise UpdateError("فشل تنزيل التحديث.") from exc
    if download.stat().st_size != asset.get("size", download.stat().st_size):
        download.unlink(missing_ok=True)
        raise UpdateError("الملف الذي تم تنزيله غير مكتمل.")
    return download


# --------------------------------------------------------------------------- public API


def check() -> Status:
    match mode():
        case "git":
            return _git_status()
        case "release":
            return _release_status()
    raise UpdateError("التحديث التلقائي غير متاح لهذه النسخة (ليست نسخة git ولا ملف تشغيل).")


def apply() -> None:
    """Download/merge the update and spawn a helper that relaunches the app once this process exits."""
    match mode():
        case "git":
            _git_apply()
            python = Path(sys.executable)
            pythonw = python.with_name("pythonw.exe")
            exe = pythonw if os.name == "nt" and pythonw.exists() else python
            args = [str(arg) for arg in sys.argv[1:] if arg != "--no-open"]
            _relaunch_after_exit([str(exe), str(settings.PROJECT_DIR / "main.py"), *args, "--no-open"])
        case "release":
            download = _release_apply()
            _relaunch_after_exit([str(Path(sys.executable).resolve())], replace=download)
        case _:
            raise UpdateError("التحديث التلقائي غير متاح لهذه النسخة.")
    logger.info("Update applied; restarting.")


def _relaunch_after_exit(command: list[str], replace: Path | None = None) -> None:
    # A PyInstaller one-file exe runs as two processes (bootloader + app); the exe stays
    # locked until both exit, so wait for the parent as well.
    pids = [os.getpid()] + ([os.getppid()] if settings.FROZEN else [])
    if os.name == "nt":
        lines = ["@echo off", "chcp 65001 >NUL", ":wait"]  # UTF-8, for non-ASCII install paths
        lines += [f'tasklist /FI "PID eq {pid}" 2>NUL | find "{pid}" >NUL && ({SLEEP_1S} & goto wait)' for pid in pids]
        if replace:
            target = command[0]
            lines += [":swap", f'move /Y "{replace}" "{target}" >NUL || ({SLEEP_1S} & goto swap)']
        lines += ["start \"\" " + " ".join(f'"{c}"' for c in command), '(goto) 2>NUL & del "%~f0"']
        script = Path(tempfile.gettempdir()) / f"work-ledger-update-{os.getpid()}.cmd"
        script.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
        subprocess.Popen(["cmd", "/c", str(script)], cwd=settings.DATA_DIR, creationflags=NO_WINDOW | NEW_GROUP,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    else:
        wait = " ".join(f"while kill -0 {pid} 2>/dev/null; do sleep 0.3; done;" for pid in pids)
        swap = f'mv -f "{replace}" "{command[0]}"; chmod +x "{command[0]}";' if replace else ""
        subprocess.Popen(["sh", "-c", f'{wait} {swap} exec "$@"', "sh", *command], cwd=settings.PROJECT_DIR,
                         start_new_session=True, close_fds=True)
