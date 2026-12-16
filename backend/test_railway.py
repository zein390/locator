import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import railway_app


class RailwayTests(unittest.IsolatedAsyncioTestCase):
    async def test_unconfigured_port_is_available_without_api(self):
        with patch.dict(os.environ, {}, clear=True):
            app = railway_app.create_app()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://example.test"
            ) as client:
                self.assertEqual((await client.get("/health")).json(), {"status": "setup"})
                self.assertEqual((await client.get("/api/me")).status_code, 404)
                self.assertEqual((await client.post("/telegram", json={})).status_code, 404)

    async def test_domain_webhook_and_miniapp(self):
        domain = "locator-test.up.railway.app"
        origin = "https://" + domain
        variables = {
            "RAILWAY_PUBLIC_DOMAIN": domain,
            "BOT_TOKEN": "12345:dummy",
            "ADMIN_IDS": "11",
            "DB_PATH": ":memory:",
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("railway_app.WEB", Path(tmp)),
            patch("config.load_dotenv"),
            patch("main.connect", new_callable=AsyncMock) as connect,
        ):
            Path(tmp, "index.html").write_text("Locator", encoding="utf-8")
            secrets = []
            for _ in range(2):
                with patch.dict(os.environ, variables, clear=True):
                    app = railway_app.create_app()
                    async with (
                        app.router.lifespan_context(app),
                        httpx.AsyncClient(
                            transport=httpx.ASGITransport(app=app), base_url=origin
                        ) as client,
                    ):
                        self.assertEqual((await client.get("/")).text, "Locator")
                        self.assertEqual((await client.get("/health")).json(), {"status": "ok"})
                        self.assertEqual((await client.get("/api/me")).status_code, 401)
                        self.assertEqual((await client.post("/telegram", json={})).status_code, 403)
                        self.assertEqual((await client.get("/config.py")).status_code, 404)
                        cfg = connect.await_args.args[2]
                        self.assertEqual(cfg.webapp, origin + "/")
                        self.assertEqual(cfg.public, origin)
                        self.assertRegex(cfg.secret, r"^[0-9a-f]{64}$")
                        secrets.append(cfg.secret)
            self.assertEqual(secrets[0], secrets[1])
