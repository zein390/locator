import asyncio
import secrets
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from urllib.parse import parse_qsl

import httpx
from aiogram import Bot
from aiogram.types import Update
from aiogram.utils.web_app import safe_parse_webapp_init_data
from config import Config
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi import Query as Param
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from jobs import Job
from proxies import Pool, ProxyList
from sources import Query, Sources
from storage import Cache
from telegram_bot import connect, dispatcher


def create_app(config=None, *, telegram=True):
    cfg = config or Config.read()
    cache = Cache(cfg.db)
    sources = Sources(cfg, cache)
    bot, dp = Bot(cfg.token), dispatcher(cfg)
    jobs: dict[int, Job] = {}
    pools = defaultdict(Pool)
    checking = set()
    tasks = set()

    def schedule(coro):
        task = asyncio.create_task(coro)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    @asynccontextmanager
    async def lifespan(app):
        await cache.open()
        if telegram:
            schedule(connect(bot, dp, cfg))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await bot.session.close()
            await sources.client.aclose()
            await cache.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.sources = sources
    app.state.bot = bot
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[cfg.origin],
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse(
            {"detail": "Проверьте параметры запроса, формат ниши и лимит."}, status_code=422
        )

    @app.middleware("http")
    async def limit_request(request: Request, call_next):
        if request.method == "POST":
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or len(size) > 8 or int(size) > 131072:
                return JSONResponse({"detail": "Слишком большой запрос"}, status_code=413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.api_route("/health", methods=["GET", "HEAD"])
    async def health():
        return {"status": "ok"}

    if cfg.public:

        @app.post("/telegram")
        async def webhook(request: Request):
            header = request.headers.get("x-telegram-bot-api-secret-token", "")
            if not secrets.compare_digest(header.encode(), cfg.secret.encode()):
                raise HTTPException(403)
            update = Update.model_validate(await request.json(), context={"bot": bot})
            await dp.feed_update(bot, update)
            return {"ok": True}

    def admin(authorization: str = Header(default="")):
        error = HTTPException(401, "Откройте приложение заново через /start в Telegram.")
        prefix, _, raw = authorization.partition(" ")
        if prefix != "tma" or not raw or len(raw) > 8192:
            raise error
        try:
            pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
            if len(dict(pairs)) != len(pairs) or any(not v for _, v in pairs):
                raise error
            data = safe_parse_webapp_init_data(cfg.token, raw)
            if not data.user or not -30 <= time.time() - data.auth_date.timestamp() <= 86400:
                raise error
        except (ValueError, TypeError, OverflowError):
            raise error
        if data.user.id not in cfg.admins:
            raise HTTPException(403, "Этот Telegram ID отсутствует в ADMIN_IDS.")
        return data.user.id

    api = APIRouter(prefix="/api", dependencies=[Depends(admin)])

    @api.get("/me")
    async def profile(uid: int = Depends(admin)):
        return dict(
            maximum=cfg.maximum,
            overture=cfg.overture,
            autocomplete=cfg.autocomplete,
            working=pools[uid].summary(),
            job=jobs[uid].snapshot() if uid in jobs else None,
        )

    @api.get("/cities")
    async def cities(q: str = Param(min_length=2, max_length=100)):
        try:
            return await sources.cities(q.strip())
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            raise HTTPException(503, "Nominatim недоступен. Повторите поиск позже.")

    def idle(uid):
        if uid in checking or (uid in jobs and jobs[uid].busy):
            raise HTTPException(409, "Дождитесь завершения текущей задачи.")

    @api.post("/proxies")
    async def check(data: ProxyList, uid: int = Depends(admin)):
        idle(uid)
        checking.add(uid)
        try:
            return await pools[uid].check(data)
        finally:
            checking.discard(uid)

    @api.delete("/proxies")
    async def clear(uid: int = Depends(admin)):
        idle(uid)
        pools.pop(uid, None)
        return {"ok": True}

    @api.post("/jobs")
    async def start(query: Query, uid: int = Depends(admin)):
        if query.limit > cfg.maximum:
            raise HTTPException(422, f"Максимум за один запуск — {cfg.maximum}.")
        city = await cache.get(query.city)
        if not city:
            raise HTTPException(422, "Выберите город из поиска заново.")
        idle(uid)
        if query.deep and query.proxy and not pools[uid].active:
            raise HTTPException(422, "Сначала проверьте прокси.")
        job = jobs[uid] = Job(uid, city, query)
        schedule(job.run(sources, pools[uid], bot))
        return job.snapshot()

    def own(job_id: str, uid: int = Depends(admin)):
        if uid not in jobs or jobs[uid].id != job_id:
            raise HTTPException(404, "Задача не найдена. Возможно, сервер перезапустился.")
        return jobs[uid]

    @api.get("/jobs/{job_id}")
    async def status(offset: int = Param(0, ge=0), job: Job = Depends(own)):
        return job.snapshot(offset)

    @api.post("/jobs/{job_id}/stop")
    async def stop(job: Job = Depends(own)):
        job.stop()
        return {"ok": True}

    @api.post("/jobs/{job_id}/retry")
    async def retry(job: Job = Depends(own)):
        idle(job.uid)
        if job.pending:
            await job.deliver(bot)
        return job.snapshot(len(job.rows))

    app.include_router(api)
    return app
