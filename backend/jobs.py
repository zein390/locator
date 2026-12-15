import asyncio
import csv
import io
import logging
import re
from dataclasses import dataclass, field
from uuid import uuid4

import httpx
from aiogram.types import BufferedInputFile
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sources import Query, SourceError

COLUMNS = {
    "name": ("Название", 32),
    "address": ("Адрес", 46),
    "phone": ("Телефон", 24),
    "site": ("Сайт", 38),
    "links": ("Ссылки из OSM", 40),
    "status": ("Проверка", 38),
    "map": ("Карта © OpenStreetMap contributors (ODbL)", 48),
}


def clean(value):
    text = re.sub(r"[\x00-\x1f]", " ", str(value))[:32000]
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def exports(rows):
    book = Workbook()
    sheet = book.active
    sheet.title = "Заведения"
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, delimiter=";")
    header = [v[0] for v in COLUMNS.values()]
    sheet.append(header)
    writer.writerow(header)
    for i, (_, width) in enumerate(COLUMNS.values(), 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
        cell = sheet.cell(1, i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="145D53")
    for row in rows:
        values = [clean(row[k]) for k in COLUMNS]
        sheet.append(values)
        writer.writerow(values)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    binary = io.BytesIO()
    book.save(binary)
    return {"xlsx": binary.getvalue(), "csv": buf.getvalue().encode("utf-8-sig")}


@dataclass
class Job:
    uid: int
    city: dict
    query: Query
    id: str = field(default_factory=lambda: uuid4().hex)
    state: str = "loading"
    checked: int = 0
    total: int = 0
    missing: int = 0
    unknown: int = 0
    rows: list = field(default_factory=list)
    error: str = ""
    pending: set = field(default_factory=lambda: {"csv", "xlsx"})
    worker: asyncio.Task | None = None

    @property
    def busy(self):
        return self.state in {"loading", "search", "stopping", "sending"}

    def snapshot(self, offset=0):
        return dict(
            id=self.id,
            city=self.city["name"],
            query=self.query.model_dump(),
            state=self.state,
            checked=self.checked,
            total=self.total,
            missing=self.missing,
            unknown=self.unknown,
            count=len(self.rows),
            rows=self.rows[offset : offset + 100],
            error=self.error,
            undelivered=sorted(self.pending) if not self.busy else [],
        )

    def stop(self):
        if self.state in {"loading", "search"}:
            self.state = "stopping"
            if self.worker:
                self.worker.cancel()

    async def scan(self, sources, pool):
        places = await sources.places(self.city, self.query)
        self.total = len(places)
        self.state = "search"
        todo = iter(places)
        q = self.query
        failures = 0

        async def consume():
            nonlocal failures
            while len(self.rows) < q.limit:
                item = next(todo, None)
                if item is None:
                    return
                row = item.copy()
                ok = True
                if q.deep and not row["site"]:
                    ok = await sources.verify(row, self.city, q, pool)
                if len(self.rows) >= q.limit:
                    return
                self.checked += 1
                if not ok:
                    failures += 1
                    self.unknown += 1
                    row["status"] = "DuckDuckGo недоступен"
                elif not row["site"]:
                    self.missing += 1
                if ok and q.deep and not item["site"]:
                    failures = 0
                if not q.only_missing or (ok and not row["site"]):
                    self.rows.append(row)
                if failures >= 5:
                    raise SourceError(
                        "DuckDuckGo не ответил пять раз подряд. Повторите позже или выберите быстрый режим."
                    )
                await asyncio.sleep(0)

        tasks = [asyncio.create_task(consume()) for _ in range(min(q.threads, q.limit))]
        try:
            while tasks:
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    t.result()
                if len(self.rows) >= q.limit:
                    break
                tasks = list(pending)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def deliver(self, bot):
        final, self.state = self.state, "sending"
        try:
            files = await asyncio.to_thread(exports, self.rows)
            for ext, data in files.items():
                if ext not in self.pending:
                    continue
                try:
                    await bot.send_document(
                        self.uid,
                        BufferedInputFile(data, filename=f"locator-{self.id[:8]}.{ext}"),
                        caption=f"{self.city['name']} · Строк: {len(self.rows)} · Без сайта: {self.missing}\n"
                        f"Не проверено: {self.unknown} · {'Готово' if final == 'done' else 'Частично'}\n"
                        "© OpenStreetMap contributors · https://www.openstreetmap.org/copyright",
                    )
                    self.pending.discard(ext)
                except Exception as exc:
                    logging.getLogger(__name__).warning("Telegram %s: %s", ext, type(exc).__name__)
        except Exception as exc:
            logging.getLogger(__name__).error("Export: %s", type(exc).__name__)
            self.error = "Ошибка формирования файлов. Попробуйте отправить повторно."
        finally:
            self.state = final

    async def run(self, sources, pool, bot):
        try:
            if self.state == "stopping":
                self.state = "stopped"
            else:
                self.worker = asyncio.create_task(self.scan(sources, pool))
                await self.worker
                self.state = "done"
        except asyncio.CancelledError:
            if self.state != "stopping":
                raise
            self.state = "stopped"
        except SourceError as exc:
            self.state, self.error = "error", str(exc)
        except (httpx.HTTPError, TimeoutError):
            self.state, self.error = "error", "Overpass недоступен. Попробуйте позже."
        except Exception:
            self.state, self.error = "error", "Не удалось обработать ответ источника."
        finally:
            self.worker = None
        if self.rows or self.state == "done":
            await self.deliver(bot)
        else:
            self.pending.clear()
