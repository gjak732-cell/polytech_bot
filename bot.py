
import asyncio
import logging
import os

from urllib.parse import urljoin, urlparse
from pathlib import PurePosixPath

import aiohttp
from bs4 import BeautifulSoup

from aiohttp import web

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, BufferedInputFile
from aiogram.webhook.aiohttp_server import (
    SimpleRequestHandler,
    setup_application
)


# Настройки Render
TOKEN = os.getenv("BOT_TOKEN")
HOST = os.getenv("RENDER_EXTERNAL_HOSTNAME")
PORT = int(os.getenv("PORT", "10000"))

WEBHOOK_PATH = "/telegram-webhook"

# Страница расписания колледжа
SCHEDULE_PAGE = "https://simfpolyteh.ru/schedule"

logging.basicConfig(level=logging.INFO)

dp = Dispatcher()


# Получение актуальной фотографии с сайта
async def get_schedule():

    timeout = aiohttp.ClientTimeout(total=40)

    headers = {
        "User-Agent": "Mozilla/5.0"
    }

    async with aiohttp.ClientSession(
        timeout=timeout,
        headers=headers
    ) as session:

        # Загружаем страницу расписания
        async with session.get(SCHEDULE_PAGE) as response:
            response.raise_for_status()
            html = await response.text()

        soup = BeautifulSoup(html, "html.parser")

        # Ищем надпись "Первый корпус"
        label = soup.find(
            string=lambda text: (
                text and "Первый корпус" in text
            )
        )

        if label is None:
            raise Exception("Не найден первый корпус")

        # Ищем ближайшую фотографию после надписи
        image = label.find_next("img")

        if image is None:
            raise Exception("Фотография не найдена")

        image_url = (
            image.get("src")
            or image.get("data-src")
        )

        # Если адрес находится в ссылке вокруг изображения
        if not image_url:
            parent = image.find_parent("a")

            if parent:
                image_url = parent.get("href")

        if not image_url:
            raise Exception("Не найден адрес фотографии")

        image_url = urljoin(SCHEDULE_PAGE, image_url)

        # Скачиваем саму фотографию
        async with session.get(image_url) as response:
            response.raise_for_status()

            content_type = response.headers.get(
                "Content-Type", ""
            )

            if not content_type.startswith("image/"):
                raise Exception("Сайт вернул не изображение")

            image_data = await response.read()

        if not image_data:
            raise Exception("Получено пустое изображение")

        extension = (
            PurePosixPath(urlparse(image_url).path).suffix
            or ".png"
        )

        return image_data, extension


# Команда старт
@dp.message(Command("start"))
async def start(message: Message):

    await message.answer(
        "Привет! 👋\n"
        "Я бот расписания Политехнического колледжа!\n\n"
        "Напиши «расписание», чтобы получить "
        "актуальное расписание первого корпуса."
    )


# Команда расписание
@dp.message(Command("raspisanie"))
@dp.message(F.text.casefold() == "расписание")
async def schedule(message: Message):

    await message.answer(
        "⏳ Загружаю актуальное расписание с сайта..."
    )

    try:
        image_data, extension = await get_schedule()

        photo = BufferedInputFile(
            image_data,
            filename=f"schedule{extension}"
        )

        await message.answer_photo(
            photo=photo,
            caption="📚 Расписание первого корпуса"
        )

    except Exception as error:

        logging.exception("Ошибка получения расписания")

        await message.answer(
            "❌ Не удалось получить расписание с сайта. "
            "Попробуй немного позже."
        )


# Проверка работы сервера
async def health(request):

    return web.Response(text="Bot is running!")


# Запуск Telegram Webhook
async def on_startup(bot: Bot):

    webhook_url = f"https://{HOST}{WEBHOOK_PATH}"

    await bot.set_webhook(webhook_url)

    logging.info("Webhook установлен: %s", webhook_url)


async def on_shutdown(bot: Bot):

    await bot.session.close()


# Главный запуск
def main():

    if not TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN")

    if not HOST:
        raise RuntimeError("Не найден RENDER_EXTERNAL_HOSTNAME")

    bot = Bot(token=TOKEN)

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    app = web.Application()

    app.router.add_get("/", health)

    SimpleRequestHandler(
        dispatcher=dp,
        bot=bot
    ).register(
        app,
        path=WEBHOOK_PATH
    )

    setup_application(
        app,
        dp,
        bot=bot
    )

    web.run_app(
        app,
        host="0.0.0.0",
        port=PORT
    )


if __name__ == "__main__":
    main()
