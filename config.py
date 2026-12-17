"""Конфігурація проєкту із змінних середовища (.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    """Налаштування Discord-бота, HenrikDev API, Supabase та HTTP-сервера."""

    discord_token: str
    henrik_api_key: str
    report_channel_id: int
    region: str
    supabase_url: str
    supabase_key: str
    port: int = 8080

    @classmethod
    def from_env(cls) -> "Config":
        """Завантажує та валідує змінні середовища."""
        load_dotenv()

        missing: list[str] = []
        required_keys = [
            "DISCORD_TOKEN",
            "HENRIK_API_KEY",
            "REPORT_CHANNEL_ID",
            "SUPABASE_URL",
            "SUPABASE_KEY",
        ]
        for key in required_keys:
            if not os.getenv(key, "").strip():
                missing.append(key)

        if missing:
            raise ValueError(
                f"Відсутні обов'язкові змінні середовища: {', '.join(missing)}. "
                "Перевірте файл .env або змінні середовища хостингу."
            )

        raw_channel_id = os.environ["REPORT_CHANNEL_ID"].strip()
        try:
            report_channel_id = int(raw_channel_id)
        except ValueError as exc:
            raise ValueError(
                f"REPORT_CHANNEL_ID має бути цілим числом, отримано: {raw_channel_id!r}"
            ) from exc

        raw_port = os.getenv("PORT", "8080").strip()
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise ValueError(f"PORT має бути цілим числом, отримано: {raw_port!r}") from exc

        region = os.getenv("REGION", "eu").strip().lower() or "eu"

        return cls(
            discord_token=os.environ["DISCORD_TOKEN"].strip(),
            henrik_api_key=os.environ["HENRIK_API_KEY"].strip(),
            report_channel_id=report_channel_id,
            region=region,
            supabase_url=os.environ["SUPABASE_URL"].strip(),
            supabase_key=os.environ["SUPABASE_KEY"].strip(),
            port=port,
        )
