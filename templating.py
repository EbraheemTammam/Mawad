"""Shared Jinja2 environment and filters."""

import datetime as dt
from dataclasses import dataclass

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


@dataclass(frozen=True)
class NavItem:
    href: str
    icon: str
    label: str
    also: tuple[str, ...] = ()  # extra path prefixes that count as this page

    def matches(self, path: str) -> bool:
        return path == self.href or any(path.startswith(p) for p in self.also)


@dataclass(frozen=True)
class NavSection:
    """A work type: its own entry in the top bar and its pages in the bar below."""

    key: str
    label: str
    icon: str
    prefix: str
    pages: tuple[NavItem, ...]

    @property
    def href(self) -> str:
        return self.pages[0].href


NAV = (
    NavSection("transport", "النقل", "i-truck", "/transport", (
        NavItem("/transport", "i-file", "الفترة الحالية", ("/transport/periods/",)),
        NavItem("/transport/periods", "i-calendar", "الفترات"),
        NavItem("/transport/dashboard", "i-chart", "التحليل"),
        NavItem("/transport/settings", "i-settings", "الإعدادات"),
    )),
    NavSection("pricing", "التسعير", "i-tag", "/pricing", (
        NavItem("/pricing", "i-history", "سجل الأعمال", ("/pricing/jobs",)),
        NavItem("/pricing/estimate", "i-sparkles", "اقتراح سعر"),
        NavItem("/pricing/analysis", "i-chart", "التحليل"),
    )),
    NavSection("loader", "اللودر", "i-clock", "/loader", (
        NavItem("/loader", "i-clock", "أيام العمل"),
    )),
)


def nav_section(path: str) -> NavSection | None:
    return next((s for s in NAV if path == s.prefix or path.startswith(s.prefix + "/")), None)


templates = Jinja2Templates(directory=settings.TEMPLATES_DIR)
templates.env.filters |= {"time_ar": format_time_ar, "hours": hours, "hm": format_hm, "num": num, "plain": plain}
templates.env.globals |= {
    "now": dt.datetime.now,
    "app_name": settings.APP_NAME,
    "app_version": settings.APP_VERSION,
    "update_settings": update_settings,
    "nav_sections": NAV,
    "nav_section": nav_section,
}
