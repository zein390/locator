import asyncio
import hashlib
import logging
import re
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from config import Config
from duckduckgo_search import DDGS
from duckduckgo_search.exceptions import RatelimitException
from overture import Places
from pydantic import BaseModel, ConfigDict, Field, model_validator

# Quick city buttons. Boundaries from © OpenStreetMap contributors via Nominatim (ODbL).
# Each entry stores the OSM relation and the S, N, W, E search limits.
PRESETS = {
    "Москва": (2555133, "Moscow", [55.5166840, 55.9577717, 37.2905020, 37.9674277]),
    "Санкт-Петербург": (
        421007,
        "Saint Petersburg",
        [59.7441481, 60.0907368, 30.0433427, 30.5671662],
    ),
    "Казань": (3437391, "Kazan", [55.6031357, 55.9307390, 48.8205846, 49.3812469]),
    "Екатеринбург": (6564910, "Yekaterinburg", [56.5937449, 56.9826914, 60.0070815, 60.9432814]),
    "Новосибирск": (366544, "Novosibirsk", [54.8009038, 55.1994565, 82.7511322, 83.1602273]),
}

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
    coords = element.get("center", element)
    return dict(
        id=key,
        name=name,
        phone=phone,
        address=address,
        email=tags.get("contact:email") or tags.get("email", ""),
        hours=tags.get("opening_hours", ""),
        source="OpenStreetMap",
        provider="© OpenStreetMap contributors · ODbL",
        lat=coords.get("lat"),
        lon=coords.get("lon"),
        site=site,
        links=raw.strip(),
        map=f"https://www.openstreetmap.org/{key}",
        status="Сайт в OSM" if site else "Нет сайта в OSM",
    )


def foundation_company(item, city):
    row = item.copy()
    street = row.pop("street")
    site = website(row["links"])
    row.update(
        address=", ".join(filter(None, (city["name"], street))),
        site=site,
        hours="",
        source="Overture Maps",
        provider=f"{row['provider']} · {row['release']} · {row['license']}",
        map=f"https://explore.overturemaps.org/#16/{row['lat']}/{row['lon']}",
        status="Сайт указан" if site else "Сайт не указан",
    )
    return row


def google_links(row):
    target = row["name"] + ", " + row["address"]
    url = "https://www.google.com/maps/search/?"
    while len(url + urlencode({"api": 1, "query": target})) > 2030:
        target = target[: len(target) * 3 // 4]
    row["google"] = url + urlencode({"api": 1, "query": target})
    destination = target
    if row.get("lat") is not None and row.get("lon") is not None:
        destination = f"{row['lat']},{row['lon']}"
    row["route"] = "https://www.google.com/maps/dir/?" + urlencode(
        {"api": 1, "destination": destination}
    )
    return row


def normalized(value):
    return re.sub(r"[\W_]+", "", value.casefold().replace("ё", "е"))


def merge_places(rows, city):
    """Keep distinct branches, but combine matching locations before filtering websites."""
    result, seen, coords, addresses = [], set(), {}, {}
    for row in rows:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        name = normalized(row["name"])
        addr = normalized(row["address"])
        address_key = (name, addr) if name and addr and addr != normalized(city["name"]) else None
        match = addresses.get(address_key)
        point = row.get("lat"), row.get("lon")
        known = all(v is not None for v in point)
        if match and known and match.get("lat") is not None and match.get("lon") is not None:
            if abs(match["lat"] - point[0]) > 0.002 or abs(match["lon"] - point[1]) > 0.003:
                match = None
        if match is None and known and name:
            for other in coords.get(name, []):
                if (
                    abs(other["lat"] - point[0]) < 0.00023
                    and abs(other["lon"] - point[1]) < 0.00034
                ):
                    match = other
                    break
        if match is None:
            match = row.copy()
            result.append(match)
            if known:
                coords.setdefault(name, []).append(match)
        else:
            for field in ("phone", "site", "email", "hours", "lat", "lon"):
                if not match.get(field) and row.get(field):
                    match[field] = row[field]
            if match["address"] == city["name"]:
                match["address"] = row["address"]
            if row["source"] not in match["source"]:
                match["source"] += " + " + row["source"]
                match["provider"] += " / " + row["provider"]
            match["links"] = " ".join(dict.fromkeys((match["links"] + " " + row["links"]).split()))
        if address_key:
            addresses[address_key] = match
        match["status"] = "Сайт указан" if match["site"] else "Сайт не указан"
    result.sort(key=lambda r: (not r["phone"], r["address"] == city["name"], not r["email"]))
    return [google_links(row) for row in result]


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
        self.overture = Places(self.client, self.cache) if cfg.overture else None

    async def cities(self, query):
        if self.cfg.nominatim == Config.nominatim and query.title() in PRESETS:
            name = query.title()
            relation, alias, box = PRESETS[name]
            city = dict(
                id=f"relation/{relation}",
                name=name,
                aliases=[alias],
                bbox=box,
                label=f"{name}, Россия",
            )
            await self.cache.put(city["id"], city, 8 * 86400)
            return [city]
        key = "geo:" + query.casefold()
        async with self.geo_lock:
            cached = await self.cache.get(key)
            if cached is not None:
                return cached
            await self.geo_gate.wait(1.1)
            response = await self.client.get(
                self.cfg.nominatim + "/search",
                params={
                    "city": query,
                    "format": "jsonv2",
                    "limit": 7,
                    "accept-language": "ru",
                    "namedetails": 1,
                },
                timeout=12,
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
                    aliases=list(
                        {
                            v
                            for k, v in (item.get("namedetails") or {}).items()
                            if k in {"name", "name:en", "name:ru", "official_name"} and v
                        }
                    ),
                )
                cities.append(city)
                await self.cache.put(city["id"], city, 8 * 86400)
            await self.cache.put(key, cities, 7 * 86400)
            return cities

    async def places(self, city, query):
        data = overpass_query(city, query)
        key = (
            "places-v3:"
            + hashlib.sha256(
                f"{city['id']}:{query.category}:{query.limit}:{data}:{self.cfg.overture}".encode()
            ).hexdigest()
        )
        async with self.map_lock:
            cached = await self.cache.get(key)
            if cached is not None:
                return cached
            tasks = [asyncio.create_task(self.osm_places(data, city), name="OpenStreetMap")]
            if self.overture:
                tasks.append(asyncio.create_task(self.open_places(city, query), name="Overture"))
            rows, errors = [], []
            pending = set(tasks)
            try:
                while pending:
                    grace = 10 if any(t.get_name() == "Overture" for t in pending) else 2.5
                    done, pending = await asyncio.wait(
                        pending,
                        timeout=grace if rows else None,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if not done:
                        break
                    for task in done:
                        try:
                            rows.extend(task.result())
                        except Exception as exc:
                            logging.warning("%s: %s", task.get_name(), type(exc).__name__)
                            errors.append(exc)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            if not rows and errors:
                if not self.overture and isinstance(errors[0], SourceError):
                    raise errors[0]
                raise SourceError(
                    "Не все каталоги ответили. Повторите поиск позже или откройте Google Карты."
                )
            places = merge_places(rows, city)
            await self.cache.put(key, places, 300 if errors or pending else 1800)
            return places

    async def open_places(self, city, query):
        async with asyncio.timeout(40):
            items = await self.overture.search(city, query)
            return [foundation_company(item, city) for item in items]

    async def osm_places(self, data, city):
        result = await self.fetch_map(data)
        if result.get("remark"):
            raise SourceError("Overpass прервал запрос. Попробуйте другую категорию.")
        return [
            company(e, city)
            for e in result["elements"]
            if e.get("tags", {}).get("name", "").strip()
        ]

    async def fetch_map(self, data):
        endpoints = [self.cfg.overpass]
        # A custom endpoint must never forward its queries to another service.
        if self.cfg.overpass == Config.overpass:
            endpoints.append("https://maps.vk.com/osm/tools/overpass/api/interpreter")
        for endpoint in endpoints:
            await self.map_gate.wait(3)
            try:
                response = await self.client.post(
                    endpoint, data={"data": data}, timeout=10 if self.overture else 50
                )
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
            status="Возможный сайт в DuckDuckGo"
            if site
            else "Сайт не найден в каталогах и DuckDuckGo",
        )
        return True
