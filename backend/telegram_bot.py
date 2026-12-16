import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)


def dispatcher(cfg):
    dp = Dispatcher()

    @dp.message(Command("start", "help"))
    async def start(message: Message):
        if (
            message.chat.type != "private"
            or not message.from_user
            or message.from_user.id not in cfg.admins
        ):
            return
        app = WebAppInfo(url=cfg.webapp)
        button = InlineKeyboardButton(text="Открыть Локатор", web_app=app)
        await message.answer(
            "Локатор ищет заведения в Overture Maps и OpenStreetMap. "
            "Выберите город, категорию и лимит. В карточках можно открыть Google Карты. "
            "Таблицы Excel и CSV я пришлю сюда.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
        )
        await message.bot.set_chat_menu_button(
            chat_id=message.chat.id, menu_button=MenuButtonWebApp(text="Локатор", web_app=app)
        )

    return dp


async def connect(bot: Bot, dp, cfg):
    while True:
        try:
            if cfg.public:
                await bot.set_webhook(
                    cfg.public + "/telegram", secret_token=cfg.secret, allowed_updates=["message"]
                )
                logging.getLogger("uvicorn.error").info("Telegram webhook registered")
                return
            await bot.delete_webhook()
            await dp.start_polling(
                bot, handle_signals=False, close_bot_session=False, allowed_updates=["message"]
            )
            return
        except Exception as exc:
            logging.warning("Telegram: %s. Повтор через 30 с.", type(exc).__name__)
            await asyncio.sleep(30)
