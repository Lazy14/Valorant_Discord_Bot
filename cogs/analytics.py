"""Cog аналітики синергії тріо, мап-пулу та зв'язок агентів."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.analytics_helpers import build_progress_bar
from utils.valorant_data import VALORANT_MAPS

if TYPE_CHECKING:
    from bot import ValorantBot

logger = logging.getLogger(__name__)


async def map_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """Автодоповнення назв карт Valorant."""
    query = current.strip().lower()
    return [
        app_commands.Choice(name=m, value=m)
        for m in VALORANT_MAPS
        if query in m.lower()
    ][:25]


class AnalyticsCog(commands.Cog):
    """Команди статистики мап-пулу та найкращих зв'язок агентів тріо."""

    def __init__(self, bot: ValorantBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="trio_stats",
        description="Статистика тріо: загальний вінрейт, найкращі/найгірші карти, Attack vs Defense.",
    )
    @app_commands.describe(map="Назва карти для детального розбору (необов'язково)")
    @app_commands.autocomplete(map=map_autocomplete)
    async def trio_stats(
        self,
        interaction: discord.Interaction,
        map: Optional[str] = None,
    ) -> None:
        await interaction.response.defer(thinking=True)

        try:
            stats = await self.bot.db.get_trio_stats(map_name=map)
        except Exception as exc:
            logger.exception("Помилка отримання статистики тріо: %s", exc)
            await interaction.followup.send("❌ Помилка при читанні статистики з Supabase.")
            return

        if stats.get("total_matches", 0) == 0:
            scope = f"на карті **{map}**" if map else "у базі даних"
            await interaction.followup.send(
                f"📭 Поки що немає збережених рейтингових матчів тріо {scope}."
            )
            return

        wr = float(stats["winrate"])
        color = (
            discord.Color.green()
            if wr >= 55.0
            else (discord.Color.gold() if wr >= 45.0 else discord.Color.red())
        )
        title = (
            f"🗺️ Аналітика тріо на карті {map}"
            if map
            else "📊 Загальна аналітика тріо (Competitive)"
        )

        embed = discord.Embed(
            title=title,
            description=(
                f"**Загальний результат:** {stats['wins']}W – {stats['losses']}L "
                f"(**{wr:.1f}% WR** за {stats['total_matches']} ігор)\n"
                f"{build_progress_bar(wr)}"
            ),
            color=color,
        )

        embed.add_field(
            name="⚔️ Атака (Attack WR)",
            value=f"**{stats['attack_wr']:.1f}%**\n({stats['attack_won']}W – {stats['attack_lost']}L)",
            inline=True,
        )
        embed.add_field(
            name="🛡️ Захист (Defense WR)",
            value=f"**{stats['defense_wr']:.1f}%**\n({stats['defense_won']}W – {stats['defense_lost']}L)",
            inline=True,
        )
        embed.add_field(
            name="🔫 Пістолетки / ACS",
            value=(
                f"Пістолетки: **{stats['pistol_wr']:.1f}%** ({stats['pistols_won']}/{stats['total_pistols']})\n"
                f"Сер. ACS тріо: **{stats['avg_trio_acs']:.0f}**"
            ),
            inline=True,
        )

        if not map:
            best_maps = stats["best_maps"][:3]
            worst_maps = stats["worst_maps"][:3]

            best_text = "\n".join(
                f"🥇 **{m['map_name']}** — **{m['winrate']:.0f}%** ({m['wins']}W-{m['losses']}L)"
                for m in best_maps
            )
            worst_text = "\n".join(
                f"🔻 **{m['map_name']}** — **{m['winrate']:.0f}%** ({m['wins']}W-{m['losses']}L)"
                for m in worst_maps
            )
            embed.add_field(name="🔥 Найкращі карти", value=best_text or "—", inline=True)
            embed.add_field(name="❄️ Найгірші карти", value=worst_text or "—", inline=True)
        else:
            # Для конкретної карти додатково показуємо найуспішнішу зв'язку агентів
            comps = await self.bot.db.get_comp_stats(map)
            if comps:
                top_comp = comps[0]
                embed.add_field(
                    name="⭐ Топ зв'язка на карті",
                    value=(
                        f"`{top_comp['trio_comp']}` — **{top_comp['winrate']:.0f}% WR** "
                        f"({top_comp['wins']}W-{top_comp['losses']}L)"
                    ),
                    inline=False,
                )

        await interaction.followup.send(embed=embed)

    @app_commands.command(
        name="comps",
        description="Топ найефективніших зв'язок із 3 агентів тріо на конкретній карті.",
    )
    @app_commands.describe(map="Назва карти Valorant")
    @app_commands.autocomplete(map=map_autocomplete)
    async def comps(
        self,
        interaction: discord.Interaction,
        map: str,
    ) -> None:
        await interaction.response.defer(thinking=True)

        try:
            comp_list = await self.bot.db.get_comp_stats(map)
        except Exception as exc:
            logger.exception("Помилка отримання зв'язок агентів для %s: %s", map, exc)
            await interaction.followup.send("❌ Не вдалося отримати дані по зв'язках із Supabase.")
            return

        if not comp_list:
            await interaction.followup.send(
                f"📭 На карті **{map}** ще немає збережених ігор тріо."
            )
            return

        embed = discord.Embed(
            title=f"🧩 Топ зв'язок агентів тріо — {map}",
            description="Рейтинг сформовано на основі історії ваших спільних рейтингових ігор.",
            color=discord.Color.blurple(),
        )

        lines: list[str] = []
        for idx, comp in enumerate(comp_list[:10], start=1):
            medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(idx, f"`#{idx}`")
            lines.append(
                f"{medal} **`{comp['trio_comp']}`**\n"
                f"┗ Ігор: **{comp['games']}** ({comp['wins']}W–{comp['losses']}L) | "
                f"WR: **{comp['winrate']:.1f}%** | "
                f"ATK {comp['attack_wr']:.0f}% / DEF {comp['defense_wr']:.0f}%"
            )

        embed.add_field(
            name=f"Усього унікальних зв'язок: {len(comp_list)}",
            value="\n\n".join(lines),
            inline=False,
        )
        await interaction.followup.send(embed=embed)


async def setup(bot: ValorantBot) -> None:
    await bot.add_cog(AnalyticsCog(bot))
