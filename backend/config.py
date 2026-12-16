import hashlib
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    token: str
    admins: frozenset[int]
    webapp: str
    contact: str
    public: str = ""
    secret: str = ""
    nominatim: str = "https://nominatim.openstreetmap.org"
    autocomplete: bool = False
    overpass: str = "https://overpass.private.coffee/api/interpreter"
    db: str = "locator.sqlite3"
    maximum: int = 1000
    overture: bool = True

    @property
    def origin(self):
        url = urlsplit(self.webapp)
        return f"{url.scheme}://{url.netloc}"

    @classmethod
    def read(cls):
        load_dotenv()

        def env(key, default=""):
            return os.getenv(key, default).strip()

        admins = frozenset(int(x) for x in re.split(r"[,\s]+", env("ADMIN_IDS")) if x)
        # Render generates base64 with characters Telegram does not accept.
        secret = env("WEBHOOK_SECRET")
        if not secret and env("WEBHOOK_SEED"):
            secret = hashlib.sha256(env("WEBHOOK_SEED").encode()).hexdigest()
        cfg = cls(
            env("BOT_TOKEN"),
            admins,
            env("WEBAPP_URL"),
            env("OSM_CONTACT"),
            env("PUBLIC_URL").rstrip("/"),
            secret,
            env("NOMINATIM_URL", cls.nominatim).rstrip("/"),
            env("NOMINATIM_AUTOCOMPLETE").lower() == "true",
            env("OVERPASS_URL", cls.overpass),
            env("DB_PATH", cls.db),
            int(env("MAX_RESULTS", "1000")),
            env("OVERTURE_ENABLED", "true" if not env("OVERPASS_URL") else "false").lower()
            == "true",
        )
        if not cfg.token or not admins or min(admins) < 1 or not cfg.contact or cfg.maximum < 1:
            raise ValueError("Проверьте BOT_TOKEN, ADMIN_IDS, OSM_CONTACT и MAX_RESULTS")
        for url in (cfg.webapp, cfg.nominatim, cfg.overpass, cfg.public or cfg.webapp):
            parts = urlsplit(url)
            if parts.scheme != "https" or not parts.hostname or parts.username:
                raise ValueError("Для адресов сервисов нужен HTTPS")
        if cfg.public and not re.fullmatch(r"[a-zA-Z0-9_-]{32,256}", cfg.secret):
            raise ValueError("Для webhook задайте WEBHOOK_SECRET (32–256 символов)")
        host = urlsplit(cfg.nominatim).hostname.rstrip(".")
        if cfg.autocomplete and (
            host == "openstreetmap.org" or host.endswith(".openstreetmap.org")
        ):
            raise ValueError("Публичный Nominatim запрещает автодополнение")
        return cfg
