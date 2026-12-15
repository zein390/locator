import asyncio
import json
import time

import aiosqlite


class Cache:
    def __init__(self, path):
        self.path = path
        self.lock = asyncio.Lock()

    async def open(self):
        self.db = await aiosqlite.connect(self.path)
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, expires REAL, value TEXT)"
        )
        await self.db.execute("DELETE FROM cache WHERE expires <= ?", (time.time(),))
        await self.db.commit()

    async def close(self):
        await self.db.close()

    async def get(self, key):
        async with self.db.execute(
            "SELECT value FROM cache WHERE key = ? AND expires > ?", (key, time.time())
        ) as cursor:
            row = await cursor.fetchone()
        return json.loads(row[0]) if row else None

    async def put(self, key, value, ttl):
        async with self.lock:
            await self.db.execute(
                "INSERT OR REPLACE INTO cache VALUES (?, ?, ?)",
                (key, time.time() + ttl, json.dumps(value, ensure_ascii=False)),
            )
            await self.db.execute("DELETE FROM cache WHERE expires <= ?", (time.time(),))
            await self.db.commit()
