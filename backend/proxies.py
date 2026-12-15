import asyncio
import ipaddress
import re
import time
from dataclasses import dataclass, field

import httpx
from pydantic import BaseModel, ConfigDict, Field

PROXY = re.compile(
    r"(?P<scheme>http|socks5)://(?:(?:[a-zA-Z0-9._~%+-]+):(?:[a-zA-Z0-9._~%+-]+)@)?"
    r"(?P<ip>[0-9.]+):(?P<port>[0-9]{1,5})"
)


class ProxyList(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lines: list[str] = Field(min_length=1, max_length=100)
    threads: int = Field(default=3, ge=1, le=10)


def label(url):
    match = PROXY.fullmatch(url)
    if not match or not 1 <= int(match["port"]) <= 65535 or len(url) > 400:
        return None
    try:
        addr = ipaddress.IPv4Address(match["ip"])
    except ValueError:
        return None
    if not addr.is_global or addr.is_multicast or addr.is_reserved:
        return None
    return f"{match['scheme']}://{addr}:{match['port']}"


@dataclass
class Pool:
    active: list[tuple[str, int]] = field(default_factory=list, repr=False)
    cursor: int = 0

    def next(self):
        if not self.active:
            raise ValueError("Нет проверенных прокси. Проверьте список в настройках.")
        url, _ = self.active[self.cursor % len(self.active)]
        self.cursor += 1
        return url

    def summary(self):
        return [{"address": label(url), "ms": ms} for url, ms in self.active]

    async def check(self, data):
        sem = asyncio.Semaphore(data.threads)

        async def test(url):
            if not label(url):
                return None
            async with sem:
                try:
                    start = time.monotonic()
                    async with (
                        asyncio.timeout(7),
                        httpx.AsyncClient(proxy=url, trust_env=False, timeout=6) as client,
                    ):
                        result = await client.get("https://duckduckgo.com/robots.txt")
                        if result.status_code == 200 and "user-agent:" in result.text.lower():
                            return (url, max(1, round(1000 * (time.monotonic() - start))))
                except (httpx.HTTPError, TimeoutError, ValueError, OSError):
                    pass
                return None

        urls = list(dict.fromkeys(x.strip() for x in data.lines if x.strip()))
        tested = await asyncio.gather(*(test(url) for url in urls))
        self.active = sorted([x for x in tested if x], key=lambda x: x[1])
        self.cursor = 0
        return {"working": self.summary(), "failed": len(urls) - len(self.active)}
