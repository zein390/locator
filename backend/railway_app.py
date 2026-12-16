"""Single-service entry point for Railway. The standalone backend remains usable."""

import hmac
import logging
import os
from pathlib import Path

from config import Config
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from main import create_app as create_api

WEB = Path(__file__).with_name("web")


def setup_app() -> FastAPI:
    """Let Railway detect the HTTP port before a public domain has been generated."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/", response_class=PlainTextResponse)
    async def instructions():
        return (
            "Локатор ожидает настройки. В Railway создайте публичный домен, "
            "задайте BOT_TOKEN и ADMIN_IDS в Variables и выполните Deploy."
        )

    @app.api_route("/health", methods=["GET", "HEAD"])
    async def setup_health():
        return {"status": "setup"}

    return app


def create_app() -> FastAPI:
    required = ("RAILWAY_PUBLIC_DOMAIN", "BOT_TOKEN", "ADMIN_IDS")
    missing = [key for key in required if not os.environ.get(key, "").strip()]
    if missing:
        logging.warning("Railway setup required: %s", ", ".join(missing))
        return setup_app()

    domain = os.environ["RAILWAY_PUBLIC_DOMAIN"].strip().rstrip("/")
    if any(c in domain for c in "/?#@:") or not domain.isascii():
        raise ValueError("RAILWAY_PUBLIC_DOMAIN must be a hostname")
    origin = "https://" + domain
    os.environ["PUBLIC_URL"] = origin
    os.environ["WEBAPP_URL"] = origin + "/"
    os.environ.setdefault("OSM_CONTACT", origin)
    if not os.environ.get("WEBHOOK_SECRET") and not os.environ.get("WEBHOOK_SEED"):
        # Stable across cold starts, so the first update after sleep is authenticated.
        key = os.environ["BOT_TOKEN"].strip().encode()
        context = ("locator:telegram-webhook:v1:" + origin).encode()
        os.environ["WEBHOOK_SECRET"] = hmac.digest(key, context, "sha256").hex()

    app = create_api(Config.read())
    # Register static files last to preserve API, health and webhook routes.
    app.mount("/", StaticFiles(directory=WEB, html=True), name="miniapp")
    return app
