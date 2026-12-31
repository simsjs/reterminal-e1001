"""One service for the screens that need data from outside: weather, fitness
(Strava), Polestar, home energy (Dominion), the Premier League and the car market.

Each screen lives in its own module and keeps its own routes, token and
refresh loop; a screen that fails never stops the others. LaraPaper still
reaches each screen by its old name (weather-bridge, strava-bridge, ...),
which are network aliases of this service in docker-compose.yml.

    GET /health   every screen's status ({"ok": ..., "screens": {...}})

Each screen module provides:
    NAME          the screen's key in /health
    router        its FastAPI routes
    start()       a list of coroutines to run in the background
    health()      a dict with at least "ok"
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request

# Set up logging before the screens are imported: some load pictures on import.
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bridges")

import cars  # noqa: E402
import dominion  # noqa: E402
import football  # noqa: E402
import polestar  # noqa: E402
import strava  # noqa: E402
import suvs  # noqa: E402
import weather  # noqa: E402

SCREENS = [weather, strava, polestar, dominion, football, cars, suvs]


@asynccontextmanager
async def lifespan(_: FastAPI):
    tasks = []
    for screen in SCREENS:
        for coro in screen.start():
            tasks.append(asyncio.create_task(coro, name=f"{screen.NAME}"))
    log.info("Started: %s", ", ".join(s.NAME for s in SCREENS))
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="bridges", lifespan=lifespan)


@app.middleware("http")
async def collapse_slashes(request: Request, call_next):
    # A Bridge URL saved with a trailing slash yields "//polestar.json"; accept it.
    path = request.scope["path"]
    if "//" in path:
        request.scope["path"] = re.sub("/{2,}", "/", path)
    return await call_next(request)

for _screen in SCREENS:
    app.include_router(_screen.router)


@app.get("/health")
async def health() -> dict[str, Any]:
    screens = {}
    for screen in SCREENS:
        try:
            screens[screen.NAME] = screen.health()
        except Exception as err:  # one screen's health never hides the others
            screens[screen.NAME] = {"ok": False, "error": f"{type(err).__name__}: {err}"}
    return {"ok": all(s.get("ok") for s in screens.values()), "screens": screens}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8765")))
