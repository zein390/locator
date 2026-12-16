"""Spatial reads from Overture Places. No full downloads, object-store keys or paid endpoints."""

import asyncio
import io
import re
from collections import OrderedDict
from urllib.parse import urlsplit

import httpx

STAC = "https://stac.overturemaps.org"
BUCKET = "overturemaps-us-west-2.s3.us-west-2.amazonaws.com"
LICENSES = {"CDLA-Permissive-2.0", "CC0-1.0"}
COLUMNS = [
    "id",
    "bbox",
    "names.primary",
    "addresses",
    "basic_category",
    "taxonomy.primary",
    "websites",
    "phones",
    "operating_status",
    "socials",
    "emails",
    "sources.list.element.dataset",
    "sources.list.element.license",
]
GROUPS = {
    "cafe": {"cafe", "coffee_shop", "cafeteria"},
    "restaurant": {"restaurant", "fast_food_restaurant"},
    "car": {
        "automotive_repair",
        "tire_dealer_and_repair",
        "truck_repair",
        "automotive_body_shop",
        "oil_change_station",
    },
    "beauty": {"beauty_salon", "hair_salon", "barber", "nail_salon", "tanning_salon"},
    "dentist": {"dental_clinic", "general_dentistry", "orthodontist", "dentist"},
    "shop": {"shopping", "supermarket", "convenience_store", "pharmacy"},
    "fitness": {
        "gym",
        "fitness_center",
        "yoga_studio",
        "pilates_studio",
        "sport_or_fitness_facility",
    },
}
TAGS = {
    "shop=bakery": "bakery",
    "shop=supermarket": "supermarket",
    "amenity=pharmacy": "pharmacy",
    "tourism=hotel": "hotel",
    "office=lawyer": "lawyer",
    "shop=florist": "florist",
    "amenity=bar": "bar",
    "amenity=cafe": "cafe",
    "amenity=restaurant": "restaurant",
    "shop=car_repair": "automotive_repair",
    "shop=hairdresser": "hair_salon",
    "shop=beauty": "beauty_salon",
    "amenity=dentist": "dental_clinic",
}


def overlaps(a, b):
    return a[0] <= b[2] and a[1] <= b[3] and a[2] >= b[0] and a[3] >= b[1]


def match_category(row, query):
    basic = row.get("basic_category") or ""
    primary = (row.get("taxonomy") or {}).get("primary") or ""
    if query.category == "custom":
        if "=" in query.niche:
            return TAGS.get(query.niche) in (primary, basic)
        return query.niche.casefold() in (row["names"]["primary"] or "").casefold()
    allowed = GROUPS[query.category]
    return (
        basic in allowed
        or primary in allowed
        or (query.category == "shop" and (basic.endswith("_store") or primary.endswith("_store")))
    )


def locality(value):
    text = (value or "").casefold().replace("ё", "е")
    return re.sub(r"[\W_]+", "", re.sub(r"^(город\s+|г\.\s*)", "", text))


def convert(row, names, query):
    name = ((row.get("names") or {}).get("primary") or "").strip()
    if not name or row.get("operating_status") in {
        "permanently_closed",
        "closed",
        "temporarily_closed",
    }:
        return None
    if not match_category(row, query):
        return None
    sources = row.get("sources") or []
    if not sources or any(s.get("license") not in LICENSES for s in sources):
        return None
    addresses = row.get("addresses") or []
    addr = next((a for a in addresses if locality(a.get("locality")) in names), None)
    if not addr:
        return None
    bbox = row["bbox"]
    return {
        "id": "overture/" + row["id"],
        "name": name,
        "street": addr.get("freeform") or "",
        "lat": round((bbox["ymin"] + bbox["ymax"]) / 2, 6),
        "lon": round((bbox["xmin"] + bbox["xmax"]) / 2, 6),
        "phone": "; ".join(row.get("phones") or []),
        "email": "; ".join(row.get("emails") or []),
        "links": " ".join((row.get("websites") or []) + (row.get("socials") or [])),
        "provider": ", ".join(sorted({s["dataset"] for s in sources if s.get("dataset")})),
        "license": ", ".join(sorted({s["license"] for s in sources})),
    }


class Window(io.RawIOBase):
    """Expose a downloaded row group at its original Parquet file offsets."""

    def __init__(self, total, start, data):
        self.total, self.start, self.data, self.pos = total, start, data, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = (0, self.pos, self.total)[whence] + offset
        return self.pos

    def read(self, n=-1):
        p = self.pos - self.start
        if p < 0 or p > len(self.data):
            raise OSError("Read outside the selected Overture block")
        chunk = self.data[p : p + n] if n >= 0 else self.data[p:]
        self.pos += len(chunk)
        return chunk


def metadata(tail):
    import pyarrow as pa
    import pyarrow.parquet as pq

    return pq.read_metadata(pa.BufferReader(b"PAR1" + tail))


def select_blocks(meta, bounds):
    columns = {meta.schema.column(i).path: i for i in range(meta.num_columns)}
    center_x, center_y = (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2
    selected = []
    for i in range(meta.num_row_groups):
        group = meta.row_group(i)

        def stat(col):
            return group.column(columns["bbox." + col]).statistics

        box = stat("xmin").min, stat("ymin").min, stat("xmax").max, stat("ymax").max
        if overlaps(box, bounds):
            first, last = group.column(0), group.column(group.num_columns - 1)
            start = first.dictionary_page_offset or first.data_page_offset
            end = (
                last.dictionary_page_offset or last.data_page_offset
            ) + last.total_compressed_size
            dist = (
                max(0, box[0] - center_x, center_x - box[2]) ** 2
                + max(0, box[1] - center_y, center_y - box[3]) ** 2
            )
            selected.append((dist, i, start, end))
    return sorted(selected)


def decode(part, meta, index, bounds, names, query):
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    with pq.ParquetFile(part, metadata=meta) as f:
        table = f.read_row_group(index, columns=COLUMNS, use_threads=False)
        bbox = table["bbox"].combine_chunks()
        x, y = bbox.field("xmin"), bbox.field("ymin")
        keep = pc.and_(
            pc.and_(pc.greater_equal(x, bounds[0]), pc.less_equal(x, bounds[2])),
            pc.and_(pc.greater_equal(y, bounds[1]), pc.less_equal(y, bounds[3])),
        )
        if query.category in GROUPS and query.category != "shop":
            import pyarrow as pa

            allowed = pa.array(sorted(GROUPS[query.category]), type=table["basic_category"].type)
            primary = table["taxonomy"].combine_chunks().field("primary")
            keep = pc.and_(
                keep,
                pc.or_(
                    pc.is_in(table["basic_category"], value_set=allowed),
                    pc.is_in(primary, value_set=allowed),
                ),
            )
        table = table.filter(keep)
        found = []
        for batch in table.to_batches(max_chunksize=1024):
            for row in batch.to_pylist():
                item = convert(row, names, query)
                if item:
                    found.append(item)
        return found


class Places:
    def __init__(self, client, cache):
        self.client, self.cache = client, cache
        self.blocks = OrderedDict()
        self.footers = OrderedDict()

    async def json(self, url):
        if not url.startswith(STAC + "/"):
            raise ValueError("Unexpected STAC host")
        key = "stac:" + url
        value = await self.cache.get(key)
        if value is None:
            try:
                res = await self.client.get(url, timeout=8)
            except httpx.TransportError:
                await asyncio.sleep(0.5)
                res = await self.client.get(url, timeout=8)
            res.raise_for_status()
            value = res.json()
            if url == STAC + "/catalog.json":
                value = {"latest": value["latest"]}
            await self.cache.put(key, value, 86400)
        return value

    async def assets(self, bounds):
        release = (await self.json(STAC + "/catalog.json"))["latest"]
        if not re.fullmatch(r"\d{4}-\d\d-\d\d\.\d+", release):
            raise ValueError("Unexpected release")
        collection = await self.json(f"{STAC}/{release}/places/place/collection.json")
        boxes = collection["extent"]["spatial"]["bbox"][1:]
        items = [link["href"] for link in collection["links"] if link["rel"] == "item"]
        if not boxes or len(items) != len(boxes):
            raise ValueError("Unsupported STAC partition index")
        for box, url in zip(boxes, items):
            if overlaps(box, bounds):
                item = await self.json(url)
                if not overlaps(item["bbox"], bounds):
                    continue
                asset = item["assets"]["aws"]
                src = asset["href"]
                if not src.startswith("https://" + BUCKET + "/release/") or not urlsplit(
                    src
                ).path.endswith(".parquet"):
                    raise ValueError("Unexpected data host")
                yield src, int(asset["file:size"]), release

    async def segment(self, url, total, start, end):
        try:
            return await self.read_segment(url, total, start, end)
        except httpx.TransportError:
            await asyncio.sleep(0.5)
            return await self.read_segment(url, total, start, end)

    async def read_segment(self, url, total, start, end):
        if not (0 <= start < end <= total and end - start <= 12 * 1024**2):
            raise ValueError("Unexpected data range")
        async with self.client.stream(
            "GET",
            url,
            headers={"Range": f"bytes={start}-{end - 1}", "Accept-Encoding": "identity"},
            timeout=12,
        ) as res:
            if (
                res.status_code != 206
                or res.headers.get("content-range") != f"bytes {start}-{end - 1}/{total}"
            ):
                raise ValueError("Partial reads unavailable")
            buf = bytearray()
            async for chunk in res.aiter_raw():
                buf.extend(chunk)
                if len(buf) > end - start:
                    raise ValueError("Oversized data range")
            if len(buf) != end - start:
                raise ValueError("Incomplete data range")
            return bytes(buf)

    async def footer(self, url, total):
        if url not in self.footers:
            data = await self.segment(url, total, max(0, total - 2 * 1024**2), total)
            n = int.from_bytes(data[-8:-4], "little") + 8
            if data[-4:] != b"PAR1":
                raise ValueError("Invalid footer")
            if n > len(data):
                data = await self.segment(url, total, total - n, total)
            if len(self.footers) >= 2:
                self.footers.popitem(last=False)
            self.footers[url] = await asyncio.to_thread(metadata, data[-n:])
        self.footers.move_to_end(url)
        return self.footers[url]

    async def search(self, city, query):
        south, north, west, east = map(float, city["bbox"])
        bounds = west, south, east, north
        names = {locality(n) for n in [city["name"], *city.get("aliases", [])] if n}
        results = []
        transferred = 0
        async for url, total, release in self.assets(bounds):
            meta = await self.footer(url, total)
            selected = await asyncio.to_thread(select_blocks, meta, bounds)
            for _, index, start, end in selected:
                key = (url, index)
                if key not in self.blocks:
                    transferred += end - start
                    if transferred > 48 * 1024**2:
                        return results
                    try:
                        chunk = await self.segment(url, total, start, end)
                    except (httpx.HTTPError, ValueError):
                        if results:
                            return results
                        raise
                    while (
                        self.blocks
                        and sum(map(len, self.blocks.values())) + len(chunk) > 20 * 1024**2
                    ):
                        self.blocks.popitem(last=False)
                    self.blocks[key] = chunk
                self.blocks.move_to_end(key)
                part = Window(total, start, self.blocks[key])
                rows = await asyncio.to_thread(decode, part, meta, index, bounds, names, query)
                for r in rows:
                    r["release"] = release
                results.extend(rows)
                if len(results) >= max(250, query.limit * 4):
                    return results
        return results
