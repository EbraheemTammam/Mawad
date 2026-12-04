"""Desktop entry point.

    uv run main.py            # native window (WebView2 on Windows)
    uv run main.py --browser  # serve only and open the default browser

Without a native GUI backend (e.g. Linux/WSL lacking GTK or Qt) it falls back
to browser mode automatically.
"""

import sys
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from importlib.util import find_spec

import uvicorn
import webview
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from webview.errors import WebViewException

import settings
from attendance.router import router
from database import init_db
from settings import logger


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title=settings.APP_TITLE, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(router)
app.mount("/static", StaticFiles(directory=settings.STATIC_DIR), name="static")


def start_server() -> tuple[uvicorn.Server, threading.Thread]:
    """Run uvicorn in a background thread and block until it is accepting connections."""
    server = uvicorn.Server(uvicorn.Config(app, host=settings.HOST, port=settings.PORT, log_level="info"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError(f"Server failed to start on {settings.HOST}:{settings.PORT}")
        time.sleep(0.05)
    return server, thread


def native_gui_available() -> bool:
    # Windows uses WebView2 and macOS uses WebKit, both built in. On Linux
    # pywebview needs GTK (system "gi" bindings) or Qt, which are optional.
    if sys.platform.startswith("linux"):
        return any(find_spec(name) for name in ("gi", "qtpy"))
    return True


def run_window(url: str) -> None:
    # WebView2 (Windows) cancels downloads unless allowed; enabling this shows a
    # native "Save as" dialog for the Excel/PDF exports.
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.create_window(settings.APP_TITLE, url, width=1280, height=820, min_size=(760, 560))
    # Non-private mode keeps localStorage (theme preference) between launches.
    webview.start(private_mode=False, storage_path=str(settings.DATA_DIR / "webview-data"))


def run_browser(url: str, thread: threading.Thread) -> None:
    logger.info("Open %s in your browser. Press Ctrl+C to quit.", url)
    webbrowser.open(url)
    while thread.is_alive():
        thread.join(0.5)


def main() -> None:
    server, thread = start_server()
    url = f"http://{settings.HOST}:{settings.PORT}"
    try:
        if "--browser" not in sys.argv and native_gui_available():
            try:
                run_window(url)
                return
            except WebViewException as exc:
                logger.warning("Native window unavailable (%s); falling back to browser mode.", exc)
        else:
            logger.info("Running in browser mode.")
        run_browser(url, thread)
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        thread.join(timeout=5)


if __name__ == "__main__":
    main()
