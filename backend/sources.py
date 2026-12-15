import asyncio
import hashlib
import re
import time
from urllib.parse import parse_qs, urlsplit

import httpx
from config import Config
from duckduckgo_search import DDGS
from duckduckgo_search.exceptions import RatelimitException
from pydantic import BaseModel, ConfigDict, Field, model_validator

TAGS = {
    "cafe": ['["amenity"="cafe"]'],
    "restaurant": ['["amenity"="restaurant"]'],
    "car": ['["shop"="car_repair"]', '["amenity"="car_repair"]'],
    "beauty": ['["shop"~"^(beauty|hairdresser)$"]'],
    "dentist": ['["amenity"="dentist"]', '["healthcare"="dentist"]'],
    "shop": ['["shop"]["shop"!~"^(no|vacant|closed)$"]'],
    "fitness": ['["leisure"="fitness_centre"]', '["sport"="fitness"]'],
}
SOCIAL = set(
    "vk.com vk.ru vkontakte.ru t.me telegram.me telegram.org wa.me whatsapp.com "
    "instagram.com instagr.am facebook.com fb.com ok.ru viber.com youtube.com "
    "tiktok.com max.ru m.me linktr.ee taplink.cc taplink.ru".split()
)
CATALOG = SOCIAL | set(
    "2gis.ru 2gis.com 2gis.kz yandex.ru yandex.com ya.ru google.com google.ru "
    "zoon.ru yell.ru flamp.ru tripadvisor.ru tripadvisor.com profi.ru avito.ru "
    "otzovik.com prodoctorov.ru maps.me spr.ru wikipedia.org duckduckgo.com "
    "booking.com foursquare.com restaurantguru.com yclients.com".split()
)


class SourceError(Exception):
    pass


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    city: str = Field(pattern=r"^(relation|node|way)/[0-9]{1,14}$")
    category: str
    niche: str = Field(default="", max_length=60)
    limit: int = Field(ge=1)
    only_missing: bool = True
    deep: bool = False
    threads: int = Field(default=3, ge=1, le=10)
    delay: int = Field(default=3, ge=1, le=10)
    proxy: bool = False

    @model_validator(mode="after")
    def validate_category(self):
        if self.category == "custom":
            if not re.fullmatch(
                r"[\w -]{2,60}|(?:shop|amenity|office|craft|leisure|healthcare|sport|tourism)=[a-z0-9_]{1,40}",
                self.niche,
            ):
                raise ValueError("Укажите название ниши или тег OSM")
        elif self.category not in TAGS:
            raise ValueError("Неизвестная категория")
        return self


def overpass_query(city, q):
    head = "[out:json][timeout:35];"
    if city["id"].startswith("relation/"):
        area = int(city["id"].split("/")[1]) + 3600000000
        head += f"area({area})->.city;"
        region = "(area.city)"
    else:
        south, north, west, east = map(float, city["bbox"])
        region = f"({south},{west},{north},{east})"
    if q.category != "custom":
        filters = TAGS[q.category]
    elif "=" in q.niche:
        key, val = q.niche.split("=")
        filters = [f'["{key}"="{val}"]']
    else:
        filters = [f'["name"~"{q.niche}",i]']
    body = "".join(f'nwr["name"]{tags}{region};' for tags in filters)
    cap = min(max(100, q.limit * 5), max(5000, q.limit))
    return f"{head}({body});out center {cap};"


def website(raw, exclude=SOCIAL):
    for part in re.split(r"[\s,;|]+", raw.strip()):
        if not part:
            continue
        try:
            url = urlsplit(part if "://" in part else "https://" + part.lstrip("/"))
            domain = (url.hostname or "").rstrip(".")
            if url.scheme not in ("http", "https") or "." not in domain or url.username:
                continue
            if not any(domain == h or domain.endswith("." + h) for h in exclude):
                return url.geturl()
        except ValueError:
            continue
    return ""


def company(element, city):
    tags = element["tags"]
    name = tags["name"].strip()
    key = f"{element['type']}/{element['id']}"
    raw = " ".join(
        tags.get(k, "")
        for k in ("website", "contact:website", "url", "contact:url", "brand:website")
    )
    address = tags.get("addr:full") or ", ".join(
        filter(
            None,
            [
                tags.get("addr:city") or city["name"],
                tags.get("addr:street") or tags.get("addr:place"),
                tags.get("addr:housenumber"),
            ],
        )
    )
    site = website(raw)
    phone = tags.get("contact:phone") or tags.get("phone") or tags.get("mobile", "")
    return dict(
        id=key,
        name=name,
        phone=phone,
        address=address,
        site=site,
        links=raw.strip(),
        map=f"https://www.openstreetmap.org/{key}",
        status="Сайт в OSM" if site else "Нет сайта в OSM",
    )


def match_site(rows, name, city):
    def normalize(s):
        return " ".join(re.findall(r"\w+", s.casefold().replace("ё", "е")))

    for result in rows[:8]:
        href = result.get("href", "")
        try:
            parts = urlsplit(href)
            if parts.hostname in {"duckduckgo.com", "www.duckduckgo.com"} and parts.path == "/l/":
                href = parse_qs(parts.query).get("uddg", [""])[0]
        except ValueError:
            continue
        site = website(href, CATALOG)
        title = normalize(result.get("title", ""))
        description = normalize(result.get("body", ""))
        if (
            site
            and normalize(name)
            and f" {normalize(name)} " in f" {title} "
            and normalize(city) in f"{title} {description}"
        ):
            return site
    return ""


def search_ddg(name, city, proxy):
    # In 8.1.1 text() overrides the requested backend with Bing.
    client = DDGS(proxy=proxy, timeout=12)
    rows = client._text_html(f'"{name}" "{city}" официальный сайт', region="ru-ru")
    if not rows:
        raise SourceError("Поисковик не вернул выдачу")
    return match_site(rows, name, city)


class Gate:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.next = 0

    async def wait(self, seconds):
        async with self.lock:
            while self.next > time.monotonic():
                await asyncio.sleep(self.next - time.monotonic())
            self.next = time.monotonic() + seconds

    def pause(self):
        self.next = time.monotonic() + 60


class Sources:
    def __init__(self, cfg, cache):
        self.cfg, self.cache = cfg, cache
        self.client = httpx.AsyncClient(
            headers={"User-Agent": f"LocatorMiniApp/1.0 ({cfg.contact})"}, timeout=50
        )
        self.geo_lock, self.map_lock = asyncio.Lock(), asyncio.Lock()
        self.geo_gate, self.map_gate, self.ddg_gate = Gate(), Gate(), Gate()
        self.slots = asyncio.Semaphore(10)

    async def cities(self, query):
        key = "geo:" + query.casefold()
        async with self.geo_lock:
            cached = await self.cache.get(key)
            if cached is not None:
                return cached
            await self.geo_gate.wait(1.1)
            response = await self.client.get(
                self.cfg.nominatim + "/search",
                params={"city": query, "format": "jsonv2", "limit": 7, "accept-language": "ru"},
            )
            if response.status_code in (403, 429):
                self.geo_gate.pause()
            response.raise_for_status()
            cities = []
            for item in response.json():
                if item.get("osm_type") not in {"relation", "node", "way"}:
                    continue
                city = dict(
                    id=f"{item['osm_type']}/{item['osm_id']}",
                    name=item["name"],
                    label=item["display_name"],
                    bbox=item["boundingbox"],
                )
                cities.append(city)
                await self.cache.put(city["id"], city, 8 * 86400)
            await self.cache.put(key, cities, 7 * 86400)
            return cities

    async def places(self, city, query):
        data = overpass_query(city, query)
        key = "osm:" + hashlib.sha256(data.encode()).hexdigest()
        async with self.map_lock:
            cached = await self.cache.get(key)
            if cached is not None:
                return cached
            result = await self.fetch_map(data)
            if result.get("remark"):
                raise SourceError(
                    "Overpass прервал запрос. Попробуйте меньший город или другую категорию."
                )
            places = [
                company(e, city)
                for e in result["elements"]
                if e.get("tags", {}).get("name", "").strip()
            ]
            await self.cache.put(key, places, 1800)
            return places

    async def fetch_map(self, data):
        endpoints = [self.cfg.overpass]
        # A custom endpoint must never forward its queries to another service.
        if self.cfg.overpass == Config.overpass:
            endpoints.append("https://maps.vk.com/osm/tools/overpass/api/interpreter")
        for endpoint in endpoints:
            await self.map_gate.wait(3)
            try:
                response = await self.client.post(endpoint, data={"data": data})
                if response.status_code in (403, 429):
                    self.map_gate.pause()
                    raise SourceError("Overpass ограничил доступ. Повторите попытку позже.")
                if response.status_code >= 500:
                    continue
                response.raise_for_status()
                payload = response.json()
                if isinstance(payload, dict) and ("elements" in payload or "remark" in payload):
                    return payload
            except (httpx.TransportError, ValueError):
                continue
        raise SourceError("Серверы Overpass не ответили или вернули ошибку. Попробуйте позже.")

    async def verify(self, row, city, query, pool):
        key = f"ddg:{city['id']}:{row['name'].casefold()}"
        site = await self.cache.get(key)
        if site is None:
            async with self.slots:
                await self.ddg_gate.wait(query.delay)
                proxy = pool.next() if query.proxy else None
                try:
                    site = await asyncio.to_thread(search_ddg, row["name"], city["name"], proxy)
                except RatelimitException:
                    self.ddg_gate.pause()
                    raise SourceError(
                        "DuckDuckGo ограничил запросы. Повторите позже или выберите быстрый режим."
                    )
                except Exception:
                    return False
                await self.cache.put(key, site, 86400)
        row.update(
            site=site,
            status="Возможный сайт в DuckDuckGo" if site else "Сайт не найден в OSM и DuckDuckGo",
        )
        return True
