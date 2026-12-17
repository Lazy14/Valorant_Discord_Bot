"""Точка входу аналітичного Discord-бота для тріо в Valorant (Ranked)."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands

from config import Config
from database.db import Database
from services.valorant_api import ValorantAPIClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger("valorant_trio_bot")

INITIAL_EXTENSIONS: tuple[str, ...] = (
    "cogs.tracker",
    "cogs.analytics",
    "cogs.session",
    "cogs.strats",
)


class ValorantBot(commands.Bot):
    """Основний клас Discord-бота з інтегрованим health-check сервером та клієнтами."""

    def __init__(self, config: Config) -> None:
        intents = discord.Intents.default()
        intents.presences = True
        intents.members = True
        super().__init__(command_prefix="!", intents=intents)
        self.config = config
        self.db = Database(url=config.supabase_url, key=config.supabase_key)
        self.valorant_api = ValorantAPIClient(api_key=config.henrik_api_key)
        self._web_runner: Optional[web.AppRunner] = None

    async def _start_health_server(self) -> None:
        """Запускає легкий aiohttp.web сервер для хмарних health-check перевірок (Render/Koyeb)."""
        app = web.Application()

        async def health_handler(_request: web.Request) -> web.Response:
            status_text = "ready" if self.is_ready() else "starting"
            return web.json_response(
                {"status": "ok", "bot": status_text},
                status=200,
            )

        app.router.add_get("/", health_handler)
        app.router.add_get("/health", health_handler)

        self._web_runner = web.AppRunner(app)
        await self._web_runner.setup()
        site = web.TCPSite(self._web_runner, host="0.0.0.0", port=self.config.port)
        await site.start()
        logger.info("Health-check HTTP-сервер запущено на 0.0.0.0:%d", self.config.port)

    async def setup_hook(self) -> None:
        """Ініціалізує сервіси, завантажує Cogs і синхронізує слеш-команди."""
        await self._start_health_server()
        await self.db.connect()
        await self.valorant_api.start()

        for extension in INITIAL_EXTENSIONS:
            await self.load_extension(extension)
            logger.info("Завантажено модуль: %s", extension)

        # Реєстрація глобального обробника помилок слеш-команд
        self.tree.on_error = self._on_app_command_error

        synced = await self.tree.sync()
        logger.info("Синхронізовано %d слеш-команд Discord.", len(synced))

    async def _on_app_command_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        """Коректно повідомляє користувача про непередбачену помилку слеш-команди."""
        logger.exception("Помилка виконання слеш-команди: %s", error)
        message = "❌ Сталася несподівана помилка під час виконання команди. Спробуйте пізніше."
        if isinstance(error, app_commands.MissingPermissions):
            message = "🚫 У вас недостатньо прав для виконання цієї команди."
        elif isinstance(error, app_commands.CommandOnCooldown):
            message = f"⏳ Зачекайте {error.retry_after:.1f} с перед повторним використанням команди."

        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    async def on_ready(self) -> None:
        assert self.user is not None
        logger.info(
            "Бот %s (ID: %d) онлайн! Серверів: %d.",
            self.user,
            self.user.id,
            len(self.guilds),
        )
        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.watching,
                name="Valorant Ranked Trio",
            )
        )

    async def close(self) -> None:
        """Коректно звільняє всі мережеві ресурси перед завершенням роботи."""
        logger.info("Завершення роботи бота...")
        await self.valorant_api.close()
        await self.db.close()
        if self._web_runner is not None:
            await self._web_runner.cleanup()
            self._web_runner = None
        await super().close()


async def main() -> None:
    config = Config.from_env()
    bot = ValorantBot(config=config)
    async with bot:
        await bot.start(config.discord_token)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Отримано сигнал зупинки (Ctrl+C). Вихід.")
