"""Shared Jinja2 environment and filters."""

import datetime as dt

from fastapi.templating import Jinja2Templates

import settings
from attendance.schemas import format_hm, format_time_ar, hours


def num(value: float | int | None, digits: int = 2) -> str:
    """1234567.5 -> '1,234,567.5'; trailing zeros dropped, '—' for None."""
    if value is None:
        return "—"
    text = f"{round(value, digits) + 0.0:,.{digits}f}"  # + 0.0 turns -0.0 into 0.0
    return text.rstrip("0").rstrip(".") if "." in text else text


def update_settings() -> dict[str, str]:
    from system import updater  # imported lazily: it depends on the transport repository

    repo_value, branch = updater.config()
    return {"repo": repo_value, "branch": branch, "mode": updater.mode()}


def plain(value: float | int | None, digits: int = 2) -> str:
    """Number for an <input type="number"> value: no thousands separators."""
    if value is None:
        return ""
    text = f"{round(value, digits) + 0.0:.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


templates = Jinja2Templates(directory=settings.TEMPLATES_DIR)
templates.env.filters |= {"time_ar": format_time_ar, "hours": hours, "hm": format_hm, "num": num, "plain": plain}
templates.env.globals |= {
    "now": dt.datetime.now,
    "app_name": settings.APP_NAME,
    "app_version": settings.APP_VERSION,
    "update_settings": update_settings,
}
