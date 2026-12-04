"""Application-wide configuration: paths, server address and logging."""

import logging
import os
import sys
import tomllib
from pathlib import Path

# When bundled with PyInstaller, read-only resources (templates, static files)
# are unpacked to a temp dir (``sys._MEIPASS``), while user data (the database)
# must live next to the executable so it survives between runs.
FROZEN = getattr(sys, "frozen", False)
PROJECT_DIR = Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", PROJECT_DIR))
DATA_DIR = Path(sys.executable).resolve().parent if FROZEN else PROJECT_DIR

DB_PATH = DATA_DIR / "db.sqlite3"
TEMPLATES_DIR = RESOURCE_DIR / "templates"
STATIC_DIR = RESOURCE_DIR / "static"
FONT_PATH = STATIC_DIR / "fonts" / "Amiri-Regular.ttf"

HOST = "127.0.0.1"
PORT = 8080

APP_TITLE = "Work Ledger"
# pyproject.toml is bundled into the executable, so this works frozen or not.
APP_VERSION = tomllib.loads((RESOURCE_DIR / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
APP_NAME = "دفتر الأعمال"
REPORT_TITLE = "بيان عدد ساعات عمل لودر أحمد تمام بشركة مواد لتدوير المخلفات"

# A windowed (console=False) PyInstaller build has no stdout/stderr, which
# crashes uvicorn's log formatter. Point them at the null device instead.
for _stream in ("stdout", "stderr"):
    if getattr(sys, _stream) is None:
        setattr(sys, _stream, open(os.devnull, "w", encoding="utf-8"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("mawad")
