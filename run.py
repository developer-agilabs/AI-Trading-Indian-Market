from __future__ import annotations

import threading
import webbrowser
import uvicorn

from app.config import APP_HOST, APP_PORT, APP_NAME


def _open_browser() -> None:
    url = f"http://{APP_HOST}:{APP_PORT}"
    try:
        webbrowser.open(url)
    except Exception:
        pass


if __name__ == "__main__":
    url = f"http://{APP_HOST}:{APP_PORT}"
    print(f"\n  {APP_NAME} running at {url}\n")
    threading.Timer(1.2, _open_browser).start()
    uvicorn.run("app.main:app", host=APP_HOST, port=APP_PORT, reload=False, log_level="info")
