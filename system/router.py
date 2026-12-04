"""App-level routes: version info and self-update."""

import threading
import uuid
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import settings
from templating import templates
from transport import repository as repo

from . import updater

router = APIRouter(prefix="/system")
BOOT_ID = uuid.uuid4().hex  # lets the "restarting" page tell the new server from the old one


@router.get("/version")
def version():
    return {"version": settings.APP_VERSION, "boot": BOOT_ID, "mode": updater.mode()}


@router.post("/update/check")
def check_update():
    try:
        return asdict(updater.check())
    except updater.UpdateError as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)


@router.post("/update", response_class=HTMLResponse)
def apply_update(request: Request):
    try:
        updater.apply()
    except updater.UpdateError as exc:
        return templates.TemplateResponse(request, "system/updating.html", {"error": str(exc)}, status_code=502)
    # Give the response time to reach the window, then quit so the helper can relaunch us.
    if quit_app := getattr(request.app.state, "quit", None):
        threading.Timer(1.0, quit_app).start()
    return templates.TemplateResponse(request, "system/updating.html", {"boot": BOOT_ID})


@router.post("/update/settings")
def save_update_settings(request: Request, repo_value: Annotated[str, Form(alias="update_repo")],
                         branch: Annotated[str, Form(alias="update_branch")] = "master"):
    repo.save_settings({"update_repo": repo_value.strip(), "update_branch": branch.strip() or "master"}, "إعدادات التحديث")
    return RedirectResponse(request.headers.get("referer") or "/", status_code=303)
