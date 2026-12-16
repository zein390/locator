import asyncio
import hashlib
import hmac
import io
import json
import time
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

import httpx
from config import Config
from main import create_app
from openpyxl import load_workbook
from proxies import Pool, label
from pydantic import ValidationError
from sources import Query, match_site, overpass_query, search_ddg, website

CONFIG = Config(
    "12345:dummy",
    frozenset({11, 12}),
    "https://test.github.io/locator/",
    "test",
    "https://test.example",
    "a" * 36,
    db=":memory:",
    overture=False,
)


def auth(uid=11, offset=0):
    fields = dict(
        auth_date=str(int(time.time()) + offset),
        user=json.dumps(dict(id=uid, first_name="T", is_bot=False)),
    )
    key = hmac.new(b"WebAppData", CONFIG.token.encode(), hashlib.sha256).digest()
    payload = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    fields["hash"] = hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()
    return {"Authorization": "tma " + urlencode(fields)}


class Tests(unittest.TestCase):
    def test_render_webhook_secret(self):
        variables = {
            "BOT_TOKEN": CONFIG.token,
            "ADMIN_IDS": "11, 12",
            "WEBAPP_URL": CONFIG.webapp,
            "OSM_CONTACT": "test",
            "PUBLIC_URL": CONFIG.public,
            "WEBHOOK_SEED": "AbC+/example=",
            "WEBHOOK_SECRET": "",
        }
        with patch.dict("os.environ", variables, clear=True), patch("config.load_dotenv"):
            self.assertRegex(Config.read().secret, r"^[0-9a-f]{64}$")
            with patch.dict("os.environ", {"NOMINATIM_AUTOCOMPLETE": "true"}):
                with self.assertRaises(ValueError):
                    Config.read()

    def test_sites(self):
        for raw in [
            "https://m.vk.com/id1",
            "instagram.com/z; wa.me/11",
            "TELEGRAM.ME/a",
            "t.me/a",
            "",
        ]:
            self.assertFalse(website(raw))
        self.assertEqual(website("vk.com/shop; https://cafe.ru"), "https://cafe.ru")
        self.assertEqual(website("notvk.com"), "https://notvk.com")
        self.assertFalse(website("javascript:alert(1)"))
        hits = [
            dict(title="Кафе Сова Москва", href="https://2gis.ru/a"),
            dict(title="Кафе Сова", body="Москва", href="https://sova.ru/"),
        ]
        self.assertEqual(match_site(hits, "Сова", "Москва"), "https://sova.ru/")
        self.assertFalse(match_site(hits, "Сова", "Тула"))
        hits[1]["href"] = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fsova.ru%2F"
        self.assertEqual(match_site(hits, "Сова", "Москва"), "https://sova.ru/")

    def test_ddg_backend(self):
        with patch("sources.DDGS") as client:
            client.return_value._text_html.return_value = [
                dict(title="Сова Москва", href="https://sova.ru/")
            ]
            self.assertEqual(search_ddg("Сова", "Москва", None), "https://sova.ru/")
            client.return_value._text_html.assert_called_once()
            client.return_value.text.assert_not_called()

    def test_proxy(self):
        for s in [
            "http://127.0.0.1:8080",
            "http://169.254.169.254:80",
            "http://10.1.1.1:1",
            "http://host:80",
            "http://8.8.8.8:0",
            "http://224.0.0.1:80",
        ]:
            self.assertIsNone(label(s))
        one, two = "http://user:pass@8.8.8.8:8080", "socks5://1.1.1.1:1080"
        pool = Pool([(one, 5), (two, 10)])
        self.assertNotIn("pass", str(pool.summary()))
        self.assertEqual([pool.next() for _ in range(3)], [one, two, one])

    def test_query(self):
        q = dict(city="relation/17", category="custom", limit=20)
        for invalid in ['foo"];out;', "amenity=foo[", "=", "a" * 61]:
            with self.assertRaises(ValidationError):
                Query(**q, niche=invalid)
        code = overpass_query({"id": q["city"]}, Query(**q, niche="shop=bakery"))
        self.assertIn("area(3600000017)", code)
        self.assertIn('["shop"="bakery"]', code)


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = self.app = create_app(CONFIG, telegram=False)
        self.ctx = app.router.lifespan_context(app)
        await self.ctx.__aenter__()
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test.example"
        )
        app.state.bot.send_document = AsyncMock()
        self.http.headers.update(auth())
        self.hits = []
        self.block = False

        async def handler(request):
            self.hits.append(request.url.host)
            if "nominatim" in request.url.host:
                return httpx.Response(
                    200,
                    json=[
                        dict(
                            osm_type="relation",
                            osm_id=17,
                            name="Тест",
                            display_name="Тест, Россия",
                            boundingbox=["1", "2", "3", "4"],
                        )
                    ],
                )
            if self.block:
                await asyncio.sleep(10)
            return httpx.Response(
                200,
                json={
                    "elements": [
                        dict(type="node", id=1, tags=dict(name="Первый", website="example.org")),
                        dict(
                            type="node",
                            id=2,
                            tags=dict(name="=1+1", website="vk.com/x", phone="+7000"),
                        ),
                        dict(type="way", id=3, tags=dict(name="Третий")),
                    ]
                },
            )

        await app.state.sources.client.aclose()
        app.state.sources.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.query = dict(city="relation/17", category="cafe", limit=1)

    async def asyncTearDown(self):
        await self.http.aclose()
        await self.ctx.__aexit__(None, None, None)

    async def test_authorization(self):
        self.http.headers.clear()
        self.assertEqual((await self.http.get("/health")).json(), {"status": "ok"})
        self.assertEqual((await self.http.head("/health")).status_code, 200)
        for headers, status in [
            ({}, 401),
            (auth(99), 403),
            (auth(offset=-90000), 401),
            (auth(offset=300), 401),
            ({"Authorization": auth()["Authorization"] + "bad"}, 401),
            (auth(), 200),
        ]:
            self.assertEqual((await self.http.get("/api/me", headers=headers)).status_code, status)
        self.assertEqual((await self.http.post("/telegram", json={})).status_code, 403)
        self.assertEqual(
            (await self.http.post("/api/proxies", json={"lines": ["a"]})).status_code, 401
        )
        self.assertEqual(
            (await self.http.get("/api/me", headers=auth() | {"Origin": CONFIG.origin})).headers[
                "Access-Control-Allow-Origin"
            ],
            CONFIG.origin,
        )

    async def test_overpass_fallback_and_throttle(self):
        source = self.app.state.sources
        source.map_gate.wait = AsyncMock()
        request = httpx.Request("POST", "https://test.example")
        source.client.post = AsyncMock(
            side_effect=[
                httpx.Response(200, text="<html>Database offline</html>", request=request),
                httpx.Response(200, json={"elements": []}, request=request),
                httpx.Response(429, request=request),
            ]
        )
        self.assertEqual(await source.fetch_map("test"), {"elements": []})
        from sources import SourceError

        with self.assertRaises(SourceError):
            await source.fetch_map("test")
        self.assertEqual(source.client.post.await_count, 3)

    async def test_webhook(self):
        from aiogram import Bot

        headers = {"X-Telegram-Bot-Api-Secret-Token": CONFIG.secret}
        payload = {
            "update_id": 42,
            "message": {
                "message_id": 7,
                "date": int(time.time()),
                "text": "/start",
                "from": {"id": 11, "is_bot": False, "first_name": "T"},
                "chat": {"type": "private", "id": 11},
            },
        }
        with patch.object(Bot, "__call__", new_callable=AsyncMock) as send:
            response = await self.http.post("/telegram", headers=headers, json=payload)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(send.await_count, 2)
            button = send.await_args_list[0].args[0].reply_markup.inline_keyboard[0][0]
            self.assertEqual(button.web_app.url, CONFIG.webapp)
            payload["message"]["from"]["id"] = 99
            await self.http.post("/telegram", headers=headers, json=payload)
            self.assertEqual(send.await_count, 2)

    async def begin(self, **args):
        for _ in range(2):
            r = await self.http.get("/api/cities", params={"q": "Тест"})
            self.assertEqual(r.json()[0]["id"], "relation/17")
        self.assertEqual(len(self.hits), 1)
        res = await self.http.post("/api/jobs", json=self.query | args)
        self.assertEqual(res.status_code, 200, res.text)
        return "/api/jobs/" + res.json()["id"]

    async def finish(self, url):
        for _ in range(100):
            job = (await self.http.get(url)).json()
            if job["state"] in {"done", "stopped", "error"}:
                return job
            await asyncio.sleep(0.01)
        self.fail("Задача не завершилась")

    async def test_search_and_exports(self):
        url = await self.begin()
        job = await self.finish(url)
        self.assertEqual(job["state"], "done", job)
        self.assertEqual(job["count"], 1)
        self.assertEqual(job["rows"][0]["id"], "node/2")
        self.assertEqual(job["missing"], 1)
        self.assertEqual((await self.http.get(url, headers=auth(12))).status_code, 404)
        self.assertFalse((await self.http.get(url + "?offset=1")).json()["rows"])
        sent = self.app.state.bot.send_document.await_args_list
        self.assertEqual(len(sent), 2)
        sheet = load_workbook(io.BytesIO(sent[0].args[1].data)).active
        self.assertEqual(sheet["A2"].value, "'=1+1")
        self.assertIn("'+7000", sent[1].args[1].data.decode("utf-8-sig"))

    async def test_deep_failure(self):
        self.app.state.sources.verify = AsyncMock(return_value=False)
        job = await self.finish(await self.begin(deep=True, limit=20))
        self.assertEqual((job["missing"], job["unknown"], job["count"]), (0, 2, 0))

    async def test_stop(self):
        self.block = True
        url = await self.begin()
        self.assertEqual((await self.http.post("/api/jobs", json=self.query)).status_code, 409)
        await self.http.post(url + "/stop", json={})
        self.assertEqual((await self.finish(url))["state"], "stopped")

    async def test_retry(self):
        self.app.state.bot.send_document.side_effect = [OSError(), None, None]
        url = await self.begin(only_missing=False, limit=3)
        job = await self.finish(url)
        self.assertEqual(job["undelivered"], ["xlsx"])
        self.assertEqual(job["rows"][0]["phone"], "+7000")
        self.assertIn("https://example.org", [row["site"] for row in job["rows"]])
        self.assertFalse((await self.http.post(url + "/retry", json={})).json()["undelivered"])
        self.assertEqual(self.app.state.bot.send_document.await_count, 3)


if __name__ == "__main__":
    unittest.main()
