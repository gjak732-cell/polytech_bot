
import asyncio
import logging
import os
import io

import aiohttp
import fitz
from PIL import Image

from bs4 import BeautifulSoup
from urllib.parse import urljoin

from aiohttp import web

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (
    Message,
    CallbackQuery,
    BufferedInputFile,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
from aiogram.webhook.aiohttp_server import (
    SimpleRequestHandler,
    setup_application
)


TOKEN = os.getenv("BOT_TOKEN")
HOST = os.getenv("RENDER_EXTERNAL_HOSTNAME")
PORT = int(os.getenv("PORT", "10000"))

WEBHOOK_PATH = "/telegram-webhook"
SCHEDULE_PAGE = "https://simfpolyteh.ru/schedule"

logging.basicConfig(level=logging.INFO)

dp = Dispatcher()


# Находим актуальный PDF расписания первого корпуса
async def get_pdf():

    timeout = aiohttp.ClientTimeout(total=60)
    headers = {"User-Agent": "Mozilla/5.0"}

    async with aiohttp.ClientSession(
        timeout=timeout,
        headers=headers
    ) as session:

        async with session.get(SCHEDULE_PAGE) as response:
            response.raise_for_status()
            html = await response.text()

        soup = BeautifulSoup(html, "html.parser")

        pdf_url = None

        for link in soup.find_all("a", href=True):
            text = link.get_text(" ", strip=True)

            if "Расписание 1 корпус" in text:
                pdf_url = urljoin(
                    SCHEDULE_PAGE,
                    link["href"]
                )
                break

        if not pdf_url:
            raise Exception("Не найден PDF первого корпуса")

        async with session.get(pdf_url) as response:
            response.raise_for_status()
            pdf_data = await response.read()

        return pdf_data


# Выделяем из PDF расписание одной группы
def extract_group_image(pdf_data, group):

    document = fitz.open(
        stream=pdf_data,
        filetype="pdf"
    )

    try:
        selected_page = None
        group_rect = None

        # Ищем страницу, на которой находится группа
        for page in document:
            matches = page.search_for(group)

            if matches:
                selected_page = page
                group_rect = matches[0]
                break

        if selected_page is None:
            raise Exception(
                f"Группа {group} не найдена в PDF"
            )

        zoom = 2

        pixmap = selected_page.get_pixmap(
            matrix=fitz.Matrix(zoom, zoom),
            alpha=False
        )

        image = Image.open(
            io.BytesIO(pixmap.tobytes("png"))
        ).convert("RGB")

        gray = image.convert("L")

        width, height = image.size

        x0 = int(width * 0.01)
        x1 = int(width * 0.99)

        # Ищем горизонтальные линии таблицы
        candidates = []

        for y in range(height):
            dark_pixels = 0

            for x in range(x0, x1, 2):
                if gray.getpixel((x, y)) < 100:
                    dark_pixels += 1

            if dark_pixels > (x1 - x0) * 0.32:
                candidates.append(y)

        # Объединяем соседние пиксели линий
        lines = []

        if candidates:
            start = candidates[0]
            previous = candidates[0]

            for y in candidates[1:]:
                if y > previous + 2:
                    lines.append((start + previous) // 2)
                    start = y

                previous = y

            lines.append((start + previous) // 2)

        if len(lines) < 3:
            raise Exception("Не удалось определить границы таблицы")

        # Находим строку нужной группы
        center_y = (
            (group_rect.y0 + group_rect.y1) / 2
        ) * zoom

        upper_lines = [
            y for y in lines if y < center_y
        ]

        lower_lines = [
            y for y in lines if y > center_y
        ]

        if not upper_lines or not lower_lines:
            raise Exception("Не найдены границы строки группы")

        row_top = max(upper_lines)
        row_bottom = min(lower_lines)

        # Верхняя часть таблицы с днями недели
        header = image.crop((
            x0,
            lines[0],
            x1,
            lines[2] + 2
        ))

        # Только строка выбранной группы
        row = image.crop((
            x0,
            row_top,
            x1,
            row_bottom
        ))

        # Объединяем заголовок и строку
        result = Image.new(
            "RGB",
            (
                max(header.width, row.width),
                header.height + row.height + 12
            ),
            "white"
        )

        result.paste(header, (0, 0))
        result.paste(row, (0, header.height + 12))

        output = io.BytesIO()

        result.save(
            output,
            format="JPEG",
            quality=95
        )

        return output.getvalue()

    finally:
        document.close()


# Кнопки выбора группы
def group_keyboard():

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="34ИСП-П",
                    callback_data="group:34ИСП-П"
                )
            ],
            [
                InlineKeyboardButton(
                    text="3ИСП-В1",
                    callback_data="group:3ИСП-В1"
                )
            ]
        ]
    )


# Команда старт
@dp.message(Command("start"))
async def start(message: Message):

    await message.answer(
        "Привет! 👋\n"
        "Я бот расписания Политехнического колледжа.\n\n"
        "Нажми кнопку ниже, чтобы выбрать свою группу "
        "и получить расписание.",
        reply_markup=group_keyboard()
    )


# Команда расписание
@dp.message(Command("raspisanie"))
@dp.message(F.text.casefold() == "расписание")
async def schedule(message: Message):

    await message.answer(
        "Выбери свою группу:",
        reply_markup=group_keyboard()
    )


# Пользователь выбрал группу
@dp.callback_query(F.data.startswith("group:"))
async def send_group_schedule(callback: CallbackQuery):

    group = callback.data.split(":", 1)[1]

    await callback.answer("Загружаю расписание...")

    await callback.message.answer(
        f"⏳ Загружаю расписание группы {group}..."
    )

    try:
        pdf_data = await get_pdf()

        image_data = await asyncio.to_thread(
            extract_group_image,
            pdf_data,
            group
        )

        photo = BufferedInputFile(
            image_data,
            filename=f"{group}.jpg"
        )

        await callback.message.answer_photo(
            photo=photo,
            caption=f"📚 Расписание группы {group}"
        )

    except Exception:

        logging.exception("Ошибка получения расписания")

        await callback.message.answer(
            "❌ Не удалось получить расписание. "
            "Попробуй немного позже."
        )


# Проверка работы сервера
async def health(request):

    return web.Response(text="Bot is running!")


# Установка webhook
async def on_startup(bot: Bot):

    webhook_url = f"https://{HOST}{WEBHOOK_PATH}"

    await bot.set_webhook(webhook_url)

    logging.info("Webhook установлен: %s", webhook_url)


async def on_shutdown(bot: Bot):

    await bot.session.close()


# Запуск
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
