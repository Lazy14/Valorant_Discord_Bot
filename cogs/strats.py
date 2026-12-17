"""Cog бази дефолтних стратегій та пре-матч помічника драфту."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from cogs.analytics import map_autocomplete
from utils.valorant_data import (
    ROLE_UA_LABELS,
    parse_random_roles,
    recommend_roles_and_agents,
    score_comp_for_needed_roles,
)

if TYPE_CHECKING:
    from bot import ValorantBot

logger = logging.getLogger(__name__)


class StratsCog(commands.Cog):
    """База дефолтів по картах і пре-матч драфт-помічник для тріо."""

    def __init__(self, bot: ValorantBot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------
    # /strat_add
    # ------------------------------------------------------------------

    @app_commands.command(
        name="strat_add",
        description="Зберегти дефолтну стратегію або сетап для карти в Supabase.",
    )
    @app_commands.describe(
        map="Назва карти Valorant",
        side="Сторона (Attack або Defense)",
        title="Коротка назва стратегії / дефолту",
        description="Детальний опис розстановки, смоків, флешок і таймінгів",
    )
    @app_commands.autocomplete(map=map_autocomplete)
    @app_commands.choices(
        side=[
            app_commands.Choice(name="Attack (Атака)", value="Attack"),
            app_commands.Choice(name="Defense (Захист)", value="Defense"),
        ]
    )
    async def strat_add(
        self,
        interaction: discord.Interaction,
        map: str,
        side: app_commands.Choice[str],
        title: str,
        description: str,
    ) -> None:
        await interaction.response.defer(thinking=True)

        try:
            saved = await self.bot.db.add_strat(
                map_name=map,
                side=side.value,
                title=title,
                description=description,
            )
        except Exception as exc:
            logger.exception("Помилка додавання стратегії: %s", exc)
            await interaction.followup.send("❌ Не вдалося зберегти стратегію в Supabase.")
            return

        side_icon = "⚔️" if side.value == "Attack" else "🛡️"
        embed = discord.Embed(
            title=f"✅ Дефолт збережено — {saved['map_name']}",
            color=discord.Color.green(),
        )
        embed.add_field(name="Сторона", value=f"{side_icon} **{side.name}**", inline=True)
        embed.add_field(name="Назва", value=f"**{saved['title']}**", inline=True)
        embed.add_field(name="Опис", value=saved["description"], inline=False)
        await interaction.followup.send(embed=embed)

    # ------------------------------------------------------------------
    # /strat
    # ------------------------------------------------------------------

    @app_commands.command(
        name="strat",
        description="Вивести всі збережені дефолти та сетапи для карти (Attack / Defense).",
    )
    @app_commands.describe(map="Назва карти Valorant")
    @app_commands.autocomplete(map=map_autocomplete)
    async def strat(
        self,
        interaction: discord.Interaction,
        map: str,
    ) -> None:
        await interaction.response.defer(thinking=True)

        try:
            strats = await self.bot.db.get_strats(map)
        except Exception as exc:
            logger.exception("Помилка отримання стратегій для %s: %s", map, exc)
            await interaction.followup.send("❌ Не вдалося завантажити стратегії з Supabase.")
            return

        if not strats:
            await interaction.followup.send(
                f"📭 Для карти **{map}** ще не додано жодного дефолту.\n"
                "Скористайтеся командою `/strat_add`, щоб створити перший сетап!"
            )
            return

        attack_strats = [s for s in strats if s["side"] == "Attack"]
        defense_strats = [s for s in strats if s["side"] == "Defense"]

        embed = discord.Embed(
            title=f"📘 Плейбук дефолтів — {map}",
            description=f"Збережено стратегій: **{len(strats)}**",
            color=discord.Color.blue(),
        )

        def _format_group(items: list[dict[str, Any]]) -> str:
            if not items:
                return "*Поки що порожньо*"
            chunks: list[str] = []
            for idx, item in enumerate(items, start=1):
                chunks.append(f"**{idx}. {item['title']}**\n{item['description']}")
            text = "\n\n".join(chunks)
            return text[:1020] + "…" if len(text) > 1024 else text

        embed.add_field(
            name="⚔️ Attack (Атака)",
            value=_format_group(attack_strats),
            inline=False,
        )
        embed.add_field(
            name="🛡️ Defense (Захист)",
            value=_format_group(defense_strats),
            inline=False,
        )

        await interaction.followup.send(embed=embed)

    # ------------------------------------------------------------------
    # /draft
    # ------------------------------------------------------------------

    @app_commands.command(
        name="draft",
        description="Пре-матч помічник: підбирає найкращу трійку агентів під піки 2 рандомів.",
    )
    @app_commands.describe(
        map="Карта, на якій зараз триває вибір агентів",
        random_roles="Ролі або агенти 2 рандомів (наприклад: '2 Duelists', 'Jett + Omen', '1 смок 1 дуеліст')",
    )
    @app_commands.autocomplete(map=map_autocomplete)
    async def draft(
        self,
        interaction: discord.Interaction,
        map: str,
        random_roles: str,
    ) -> None:
        await interaction.response.defer(thinking=True)

        parsed_randoms = parse_random_roles(random_roles)
        needed_roles, recommended_agents = recommend_roles_and_agents(map, parsed_randoms)

        try:
            historical_comps = await self.bot.db.get_comp_stats(map)
        except Exception as exc:
            logger.exception("Помилка отримання історії зв'язок у /draft: %s", exc)
            historical_comps = []

        # Оцінюємо історичні зв'язки тріо за відповідністю до піків рандомів + вінрейтом
        ranked_history: list[tuple[int, int, float, int, dict[str, Any]]] = []
        for comp in historical_comps:
            matched, overload_penalty = score_comp_for_needed_roles(
                trio_comp=comp["trio_comp"],
                needed_roles=needed_roles,
                random_roles=parsed_randoms,
            )
            ranked_history.append(
                (
                    -overload_penalty,  # без перевантаження однієї ролі
                    matched,  # більше збігів із потрібними ролями
                    float(comp["winrate"]),
                    int(comp["games"]),
                    comp,
                )
            )
        ranked_history.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)

        # Відображення розпізнаних піків рандомів
        if parsed_randoms:
            randoms_summary = ", ".join(
                f"{count}× {role}" for role, count in parsed_randoms.items()
            )
        else:
            randoms_summary = f"Не вдалося точно розпізнати (`{random_roles}`), використано базовий баланс"

        embed = discord.Embed(
            title=f"🧠 Пре-матч драфт-помічник — {map}",
            description=f"**Піки рандомів:** {randoms_summary}",
            color=discord.Color.teal(),
        )

        # 1. Найкращі історичні зв'язки з БД (якщо є релевантні)
        matching_history = [item for item in ranked_history if item[0] == 0 and item[1] >= 2][:3]
        if matching_history:
            hist_lines: list[str] = []
            for idx, (_, matched, _, _, comp) in enumerate(matching_history, start=1):
                fit_tag = "🎯 Ідеальний баланс" if matched == 3 else "✅ Гарний баланс"
                hist_lines.append(
                    f"**{idx}. `{comp['trio_comp']}`** ({fit_tag})\n"
                    f"┗ Історія на {map}: **{comp['winrate']:.0f}% WR** "
                    f"({comp['wins']}W–{comp['losses']}L за {comp['games']} ігор)"
                )
            embed.add_field(
                name="🏆 Найкращі перевірені зв'язки вашого тріо",
                value="\n\n".join(hist_lines),
                inline=False,
            )
        elif historical_comps:
            best_any = historical_comps[0]
            embed.add_field(
                name="📂 Історія тріо на цій карті",
                value=(
                    "Немає ідеально збалансованої зв'язки під цих рандомів у вашій історії.\n"
                    f"Найуспішніша загалом на {map}: **`{best_any['trio_comp']}`** "
                    f"({best_any['winrate']:.0f}% WR, {best_any['games']} ігор)."
                ),
                inline=False,
            )

        # 2. Збалансована рекомендація ролей + мета-агентів для карти
        roles_display = " + ".join(f"**{r}**" for r in needed_roles)
        paired_lines = [
            f"• {ROLE_UA_LABELS.get(role, role)} → **`{agent}`**"
            for role, agent in zip(needed_roles, recommended_agents)
        ]
        embed.add_field(
            name="⚖️ Рекомендований збалансований пік для тріо",
            value=f"Потрібні ролі: {roles_display}\n\n" + "\n".join(paired_lines),
            inline=False,
        )

        embed.set_footer(text="Порада: використайте /strat, щоб одразу переглянути дефолти для цієї карти.")
        await interaction.followup.send(embed=embed)


async def setup(bot: ValorantBot) -> None:
    await bot.add_cog(StratsCog(bot))
