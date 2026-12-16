import io
import unittest
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
from config import Config
from jobs import Job, exports
from openpyxl import load_workbook
from overture import BUCKET, STAC, Places
from sources import Query, SourceError, Sources, company, merge_places
from storage import Cache

CITY = {"name": "Казань", "aliases": ["Kazan"], "id": "relation/1", "bbox": [55, 56, 48, 50]}
QUERY = Query(city=CITY["id"], category="cafe", limit=10)


def point(
    id, city="Казань", category="cafe", lon=49.1, license="CDLA-Permissive-2.0", status="open"
):
    return {
        "id": str(id),
        "names": {"primary": "Чай & кофе"},
        "basic_category": category,
        "operating_status": status,
        "taxonomy": {"primary": category},
        "sources": [{"dataset": "test", "license": license}],
        "bbox": {"xmin": lon, "xmax": lon, "ymin": 55.6, "ymax": 55.6},
        "phones": ["+7000"],
        "emails": ["test@example.org"],
        "socials": ["https://vk.com/test"],
        "websites": ["https://t.me/test"],
        "addresses": [{"locality": city, "freeform": "Мира 1"}],
    }


class MapsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        cache = Cache(":memory:")
        await cache.open()
        self.addAsyncCleanup(cache.close)
        self.sources = Sources(Config("", frozenset(), "", "test"), cache)
        self.addAsyncCleanup(self.sources.client.aclose)
        self.requests = []
        buf = io.BytesIO()
        data = pa.Table.from_pylist(
            [
                point(1, city="Kazan"),
                point(2, city="Другой"),
                point(3, category="shop"),
                point(4, license="unknown"),
                point(5, status="permanently_closed"),
                point(6, lon=60.3),
                point(7, lon=60.4),
                point(8, lon=60.5),
            ]
        )
        pq.write_table(data, buf, row_group_size=5)
        self.raw = buf.getvalue()
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.response))
        self.addAsyncCleanup(client.aclose)
        self.places = self.sources.overture = Places(client, cache)

    def response(self, request):
        path = request.url.path
        self.requests.append(path)
        bbox = [48, 55, 61, 56]
        if path == "/catalog.json":
            return httpx.Response(200, json={"latest": "2026-01-10.0"})
        if path.endswith("collection.json"):
            return httpx.Response(
                200,
                json={
                    "extent": {"spatial": {"bbox": [[-180, -90, 180, 90], bbox, [1, 1, 2, 2]]}},
                    "links": [
                        {"rel": "item", "href": STAC + "/test.json"},
                        {"rel": "item", "href": STAC + "/unused.json"},
                    ],
                },
            )
        if path == "/test.json":
            return httpx.Response(
                200,
                json={
                    "bbox": bbox,
                    "assets": {
                        "aws": {
                            "href": f"https://{BUCKET}/release/test.parquet",
                            "file:size": len(self.raw),
                        }
                    },
                },
            )
        self.assertEqual(path, "/release/test.parquet")
        start, end = map(int, request.headers["Range"].removeprefix("bytes=").split("-"))
        return httpx.Response(
            206,
            headers={"Content-Range": f"bytes {start}-{end}/{len(self.raw)}"},
            stream=httpx.ByteStream(self.raw[start : end + 1]),
        )

    async def test_quick_city_without_network(self):
        self.sources.client.get = AsyncMock(side_effect=AssertionError("network"))
        for name in ["Казань", "санкт-петербург", "Москва", "Екатеринбург", "Новосибирск"]:
            (city,) = await self.sources.cities(name)
            self.assertEqual(city["name"], name.title())
            self.assertEqual(city, await self.sources.cache.get(city["id"]))

    async def test_range_selection_cache_and_source_failure(self):
        self.sources.osm_places = AsyncMock(side_effect=SourceError("offline"))
        job = Job(1, CITY, QUERY)
        await job.scan(self.sources, None)
        self.assertEqual(job.catalogs, ["Overture Maps"])
        self.assertEqual(job.missing, 1)
        self.assertEqual(job.rows[0]["id"], "overture/1")
        self.assertEqual(job.rows[0]["email"], "test@example.org")
        self.assertEqual(self.requests.count("/release/test.parquet"), 2)
        self.assertNotIn("/unused.json", self.requests)
        count = len(self.requests)
        self.assertEqual(len(await self.places.search(CITY, QUERY)), 1)
        self.assertEqual(len(self.requests), count)
        row = job.rows[0]
        self.assertEqual(
            parse_qs(urlsplit(row["google"]).query)["query"], ["Чай & кофе, Казань, Мира 1"]
        )
        self.assertEqual(parse_qs(urlsplit(row["route"]).query)["destination"], ["55.6,49.1"])
        files = exports(job.rows)
        book = load_workbook(io.BytesIO(files["xlsx"]))
        self.assertIn("Источники", book.sheetnames)
        for key, cell in (("google", "E2"), ("route", "F2")):
            self.assertEqual(book.active[cell].hyperlink.target, row[key])
            self.assertIn(row[key], files["csv"].decode("utf-8-sig"))

    async def test_merge_before_filtering_keep_distant_branch(self):
        osm = company(
            dict(
                type="node",
                id=2,
                lat=55.60005,
                lon=49.1,
                tags={"name": "Чай & кофе", "website": "example.org", "opening_hours": "24/7"},
            ),
            CITY,
        )
        self.sources.osm_places = AsyncMock(return_value=[osm, osm])
        job = Job(1, CITY, QUERY)
        await job.scan(self.sources, None)
        self.assertEqual((job.total, job.missing, len(job.rows)), (1, 0, 0))
        rows = await self.sources.places(CITY, QUERY)
        self.assertEqual(
            (rows[0]["site"], rows[0]["phone"], rows[0]["hours"]),
            ("https://example.org", "+7000", "24/7"),
        )
        branch = dict(osm, id="node/3", lon=49.9)
        self.assertEqual(len(merge_places([osm, branch], CITY)), 2)

    async def test_same_address_different_coordinates(self):
        first = company(
            {
                "type": "node",
                "id": 9,
                "lat": 55.6,
                "lon": 49.11,
                "tags": {"name": "A", "addr:full": "Казань, Мира 1/2"},
            },
            CITY,
        )
        shifted = dict(first, id="node/10", lon=49.12)
        other = dict(shifted, id="node/11", address="Казань, Мира 12", lon=49.13)
        self.assertEqual(len(merge_places([first, shifted, other], CITY)), 2)

    async def test_bad_range_rejected_and_osm_still_works(self):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200))
        ) as client:
            places = Places(client, None)
            with self.assertRaises(ValueError):
                await places.segment("https://example.org/x", 10, 0, 5)
        self.places.search = AsyncMock(side_effect=httpx.ConnectTimeout("timeout"))
        row = company({"type": "node", "id": 9, "tags": {"name": "A"}}, CITY)
        self.sources.osm_places = AsyncMock(return_value=[row])
        rows = await self.sources.places(CITY, QUERY)
        self.assertEqual(rows[0]["source"], "OpenStreetMap")
        self.assertEqual(parse_qs(urlsplit(rows[0]["route"]).query)["destination"], ["A, Казань"])
