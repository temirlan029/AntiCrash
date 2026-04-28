# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "discord.py>=2.3.0",
#     "python-dotenv>=1.0.0",
# ]
# ///

import os
import json
import logging
import asyncio
import discord
from dotenv import load_dotenv
from discord.ext import commands

# Включаем логирование discord.py для отладки
logging.basicConfig(level=logging.INFO)

# Загрузка переменных окружения из .env
load_dotenv()


def load_config() -> dict:
    """Загружает конфигурацию из config.json."""
    with open("config.json", "r", encoding="utf-8") as f:
        return json.load(f)


# Загрузка конфигурации при старте
config = load_config()

# Токен берётся из .env, а не из config.json
TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise ValueError("BOT_TOKEN не найден в .env файле!")

# Создание экземпляра бота с полными интентами
intents = discord.Intents.all()
bot = commands.Bot(command_prefix="!", intents=intents)

# Сохраняем конфиг в атрибут бота, чтобы коги имели к нему доступ
bot.config = config


@bot.event
async def on_ready():
    """Вызывается когда бот успешно подключился к Discord."""
    print(f"[AntiCrash] Бот {bot.user} запущен и готов к работе!")
    print(f"[AntiCrash] Серверов: {len(bot.guilds)}")
    print(f"[AntiCrash] Whitelist: {config['whitelist']}")


async def load_extensions():
    """Загружает все коги (расширения) бота."""
    cogs = [
        "cogs.anticrash",
        "cogs.antinuke",
        "cogs.logging",
        "cogs.recovery",
        "cogs.commands",
    ]
    for cog in cogs:
        try:
            await bot.load_extension(cog)
            print(f"[AntiCrash] Ког '{cog}' успешно загружен.")
        except Exception as e:
            print(f"[AntiCrash] Ошибка при загрузке кога '{cog}': {e}")


async def main():
    """Главная точка входа: загрузка когов и запуск бота."""
    async with bot:
        await load_extensions()
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
