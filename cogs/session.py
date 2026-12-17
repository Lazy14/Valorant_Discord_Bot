"""Cog менеджменту ігрових сесій та аналізу втоми (Elo Protection)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from utils.analytics_helpers import (
    build_progress_bar,
    evaluate_fatigue_alert,
    format_rr,
)

if TYPE_CHECKING:
    from bot import ValorantBot

logger = logging.getLogger(__name__)


class SessionCog(commands.Cog):
    """Статистика ігрових сесій та історичний звіт по втомі тріо."""

    def __init__(self, bot: ValorantBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="session",
        description="Статистика поточної (або останньої) ігрової сесії: W/L, RR, динаміка ACS.",
    )
    async def session(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)

        try:
            details = await self.bot.db.get_session_details()
        except Exception as exc:
            logger.exception("Помилка отримання даних сесії: %s", exc)
            await interaction.followup.send("❌ Не вдалося завантажити дані сесії з Supabase.")
            return

        if details is None:
            await interaction.followup.send(
                "📭 Ігрових сесій ще немає. Зіграйте перший рейтинговий матч у складі тріо!"
            )
            return

        now = datetime.now(timezone.utc)
        minutes_since_last = (now - details["last_match_at"]).total_seconds() / 60.0
        is_active = minutes_since_last <= 90.0
        status_badge = "🟢 Активна сесія" if is_active else "⚪ Остання завершена сесія"

        baseline_acs, baseline_count = await self.bot.db.get_baseline_trio_acs(
            exclude_session_id=details["session_id"]
        )
        fatigue = evaluate_fatigue_alert(
            consecutive_losses=int(details["consecutive_losses"]),
            session_avg_acs=float(details["session_avg_acs"]),
            baseline_avg_acs=baseline_acs,
            baseline_matches_count=baseline_count,
        )

        if fatigue.triggered:
            color = discord.Color.dark_red()
        elif details["wins"] > details["losses"]:
            color = discord.Color.green()
        elif details["wins"] < details["losses"]:
            color = discord.Color.red()
        else:
            color = discord.Color.gold()

        embed = discord.Embed(
            title=f"🎮 Ігрова сесія — {status_badge}",
            description=f"ID сесії: `{details['session_id']}`",
            color=color,
            timestamp=details["last_match_at"],
        )

        embed.add_field(
            name="Результат",
            value=(
                f"Ігор: **{details['games_count']}**\n"
                f"Рахунок: **{details['wins']}W – {details['losses']}L** ({details['winrate']:.0f}%)"
            ),
            inline=True,
        )
        embed.add_field(
            name="Дельта RR",
            value=(
                f"Сер. на гравця: **{format_rr(details['avg_player_rr_delta'])} RR**\n"
                f"Сумарно тріо: **{format_rr(details['total_trio_rr_delta'])} RR**"
            ),
            inline=True,
        )
        embed.add_field(
            name="Середній ACS тріо",
            value=(
                f"Сесія: **{details['session_avg_acs']:.0f}**\n"
                + (
                    f"Базовий: **{baseline_acs:.0f}**"
                    if baseline_count > 0
                    else "Базовий: *збирається*"
                )
            ),
            inline=True,
        )

        # RR по кожному гравцю
        if details["per_player_rr"]:
            rr_lines = [
                f"• `{item['name']}`: **{format_rr(item['rr_delta'])} RR**"
                for item in details["per_player_rr"]
            ]
            embed.add_field(
                name="👥 RR за сесію по гравцях",
                value="\n".join(rr_lines),
                inline=False,
            )

        # Динаміка середнього ACS по іграх сесії
        timeline_lines: list[str] = []
        prev_acs: float | None = None
        for g in details["games"]:
            icon = "✅" if g["won"] else "❌"
            curr_acs = float(g["trio_avg_acs"])
            trend = ""
            if prev_acs is not None:
                diff = curr_acs - prev_acs
                if diff > 10:
                    trend = f" (📈 +{diff:.0f})"
                elif diff < -10:
                    trend = f" (📉 {diff:.0f})"
            prev_acs = curr_acs
            timeline_lines.append(
                f"{icon} **Гра #{g['game_number']}** — {g['map_name']} (`{g['score']}`) | "
                f"ACS тріо: **{curr_acs:.0f}**{trend} | Сер. RR: **{format_rr(g['avg_rr_change'])}**"
            )

        embed.add_field(
            name="📉 Динаміка ігор та ACS у сесії",
            value="\n".join(timeline_lines),
            inline=False,
        )

        if fatigue.triggered:
            embed.add_field(
                name="🚨 Elo Protection: АКТИВНЕ ПОПЕРЕДЖЕННЯ",
                value=(
                    f"Серія поразок: **{fatigue.consecutive_losses} поспіль**, "
                    f"ACS впав на **{fatigue.acs_drop_percent:.1f}%** нижче базового рівня.\n"
                    "🛑 Рекомендуємо взяти паузу перед наступним матчем!"
                ),
                inline=False,
            )
        else:
            embed.add_field(
                name="🛡️ Elo Protection",
                value="🟢 Показники форми в нормі — втоми не зафіксовано.",
                inline=False,
            )

        await interaction.followup.send(embed=embed)

    @app_commands.command(
        name="fatigue_report",
        description="Аналіз всієї історії: вінрейт і ACS тріо залежно від номера катки в сесії.",
    )
    async def fatigue_report(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)

        try:
            report = await self.bot.db.get_fatigue_breakdown()
        except Exception as exc:
            logger.exception("Помилка формування звіту по втомі: %s", exc)
            await interaction.followup.send("❌ Не вдалося сформувати звіт із Supabase.")
            return

        if report["total_matches"] == 0:
            await interaction.followup.send(
                "📭 Недостатньо матчів у базі даних для аналізу втоми."
            )
            return

        embed = discord.Embed(
            title="🧠 Звіт по втомі тріо (Elo Protection Analytics)",
            description=(
                f"Проаналізовано **{report['total_matches']}** матчів у "
                f"**{report['total_sessions']}** ігрових сесіях."
            ),
            color=discord.Color.orange(),
        )

        buckets = report["buckets"]
        for label in ("1–2 гра", "3–4 гра", "5+ гра"):
            b = buckets[label]
            if b["games"] == 0:
                val = "Немає зіграних матчів у цьому діапазоні."
            else:
                val = (
                    f"{build_progress_bar(b['winrate'])} **{b['winrate']:.1f}% WR**\n"
                    f"Ігор: **{b['games']}** ({b['wins']}W – {b['losses']}L) | "
                    f"Середній ACS тріо: **{b['avg_acs']:.0f}**"
                )
            embed.add_field(name=f"🎯 {label} у сесії", value=val, inline=False)

        # Автоматичний висновок для тріо
        early = buckets["1–2 гра"]
        mid = buckets["3–4 гра"]
        late = buckets["5+ гра"]

        if late["games"] >= 3 and early["games"] >= 3 and (early["winrate"] - late["winrate"]) >= 12.0:
            conclusion = (
                f"⚠️ На **5+ грі** вінрейт тріо падає на **{early['winrate'] - late['winrate']:.1f}%** "
                "порівняно зі стартом сесії. Оптимальний ліміт — до 4 матчів за вечір."
            )
        elif mid["games"] >= 3 and early["games"] >= 3 and (early["winrate"] - mid["winrate"]) >= 12.0:
            conclusion = (
                f"⚠️ Помітне просідання вже на **3–4 грі** (-{early['winrate'] - mid['winrate']:.1f}% WR). "
                "Робіть короткі 10-хвилинні перерви після кожних 2 матчів."
            )
        elif late["games"] >= 3 and late["winrate"] >= 55.0:
            conclusion = "🔥 Тріо чудово тримає концентрацію навіть у довгих сесіях (5+ ігор)!"
        else:
            conclusion = "ℹ️ Збирайте більше матчів у довших сесіях для точнішого визначення межі втоми."

        embed.add_field(name="💡 Висновок", value=conclusion, inline=False)
        await interaction.followup.send(embed=embed)


async def setup(bot: ValorantBot) -> None:
    await bot.add_cog(SessionCog(bot))
