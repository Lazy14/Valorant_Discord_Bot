"""Cog авто-трекінгу матчів тріо, реєстрації гравців та пост-матч звітів."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Optional, Sequence

import discord
from discord import app_commands
from discord.ext import commands, tasks

from services.valorant_api import (
    ParsedMatch,
    PlayerNotFoundError,
    RateLimitExceededError,
    ValorantAPIError,
)
from utils.analytics_helpers import (
    FatigueAlert,
    compute_session_id,
    evaluate_fatigue_alert,
    format_rr,
)

if TYPE_CHECKING:
    from bot import ValorantBot

logger = logging.getLogger(__name__)

VALORANT_LAUNCH_COOLDOWN_SECONDS = 30 * 60  # Кулдаун сповіщення про запуск Valorant (30 хв)


@dataclass(slots=True)
class MatchCheckResult:
    """Результат одного циклу перевірки нових матчів тріо."""

    players_count: int = 0
    checked_matches: int = 0
    trio_matches_found: int = 0
    processed_matches: list[ParsedMatch] = field(default_factory=list)
    error: Optional[str] = None


class TrackerCog(commands.Cog):
    """Моніторинг рейтингових ігор тріо та автоматична публікація звітів."""

    def __init__(self, bot: ValorantBot) -> None:
        self.bot = bot
        self._check_lock = asyncio.Lock()
        self._registered_discord_ids: set[int] = set()
        self._valorant_launch_cooldowns: dict[int, float] = {}

    async def cog_load(self) -> None:
        """Завантажує кеш гравців і запускає фоновий цикл перевірки матчів."""
        await self._refresh_player_cache()
        if not self.check_new_matches.is_running():
            self.check_new_matches.start()

    async def cog_unload(self) -> None:
        """Зупиняє фоновий цикл при вивантаженні Cog."""
        if self.check_new_matches.is_running():
            self.check_new_matches.cancel()

    def _sync_registered_players_cache(self, players: list[dict[str, Any]]) -> None:
        """Оновлює кеш discord_id зареєстрованих гравців тріо."""
        self._registered_discord_ids = {int(p["discord_id"]) for p in players}

    async def _refresh_player_cache(self) -> None:
        """Підтягує список discord_id із Supabase у локальний кеш."""
        try:
            players = await self.bot.db.get_players()
            self._sync_registered_players_cache(players)
            logger.info("Оновлено кеш гравців тріо (%d гравців).", len(self._registered_discord_ids))
        except Exception as exc:
            logger.warning("Не вдалося завантажити кеш гравців із Supabase: %s", exc)

    # ------------------------------------------------------------------
    # Сповіщення про запуск Valorant (on_presence_update)
    # ------------------------------------------------------------------

    @staticmethod
    def _is_playing_valorant(activities: Sequence[Any]) -> bool:
        """Перевіряє, чи є серед активностей гра 'VALORANT' (без врахування регістру)."""
        for activity in activities:
            if getattr(activity, "type", None) != discord.ActivityType.playing:
                continue
            name = getattr(activity, "name", None)
            if isinstance(name, str) and name.strip().lower() == "valorant":
                return True
        return False

    @commands.Cog.listener()
    async def on_presence_update(
        self,
        before: discord.Member,
        after: discord.Member,
    ) -> None:
        """Надсилає сповіщення в канал звітів, коли гравець тріо запускає Valorant."""
        if after.bot:
            return
        if after.id not in self._registered_discord_ids:
            return
        if self._is_playing_valorant(before.activities) or not self._is_playing_valorant(after.activities):
            return

        now = time.monotonic()
        last_notified = self._valorant_launch_cooldowns.get(after.id)
        if last_notified is not None and (now - last_notified) < VALORANT_LAUNCH_COOLDOWN_SECONDS:
            return

        self._valorant_launch_cooldowns[after.id] = now

        channel = await self._get_report_channel()
        if channel is not None:
            await channel.send(f"🟢 {after.mention} зайшов у **Valorant**!")
            logger.info("Надіслано сповіщення про запуск Valorant для гравця %s (%d).", after, after.id)

    # ------------------------------------------------------------------
    # Слеш-команда: /setup_player
    # ------------------------------------------------------------------

    @app_commands.command(
        name="setup_player",
        description="Зареєструвати або оновити гравця тріо (підтягує PUUID з Riot API).",
    )
    @app_commands.describe(
        riot_name="Ім'я гравця у Valorant (без #тегу)",
        riot_tag="Тег гравця після # (наприклад, EUW або 1337)",
        discord_user="Користувач Discord (за замовчуванням — ви)",
    )
    async def setup_player(
        self,
        interaction: discord.Interaction,
        riot_name: str,
        riot_tag: str,
        discord_user: Optional[discord.Member] = None,
    ) -> None:
        await interaction.response.defer(thinking=True)

        target_user = discord_user or interaction.user
        clean_name = riot_name.strip()
        clean_tag = riot_tag.strip().lstrip("#")

        if not clean_name or not clean_tag:
            await interaction.followup.send(
                "❌ Вкажіть коректні `riot_name` та `riot_tag` (наприклад: `TenZ` і `0505`).",
                ephemeral=True,
            )
            return

        try:
            account = await self.bot.valorant_api.get_account(clean_name, clean_tag)
        except PlayerNotFoundError:
            await interaction.followup.send(
                f"❌ Акаунт **{clean_name}#{clean_tag}** не знайдено. Перевірте написання імені та тегу.",
            )
            return
        except RateLimitExceededError:
            await interaction.followup.send(
                "⏳ HenrikDev API тимчасово обмежив запити (429). Спробуйте ще раз через хвилину.",
            )
            return
        except ValorantAPIError as exc:
            logger.error("Помилка HenrikDev API у /setup_player: %s", exc)
            await interaction.followup.send(
                f"❌ Помилка при зверненні до Valorant API: `{exc.message}`",
            )
            return

        region = account.region or self.bot.config.region
        try:
            await self.bot.db.upsert_player(
                discord_id=target_user.id,
                riot_name=account.name,
                riot_tag=account.tag,
                puuid=account.puuid,
                region=region,
            )
            players = await self.bot.db.get_players()
            self._sync_registered_players_cache(players)
        except Exception as exc:
            logger.exception("Помилка збереження гравця у Supabase: %s", exc)
            await interaction.followup.send(
                "❌ Не вдалося зберегти гравця в Supabase. Перевірте підключення до БД.",
            )
            return

        embed = discord.Embed(
            title="✅ Гравця тріо успішно збережено",
            color=discord.Color.green(),
        )
        embed.add_field(name="Discord", value=target_user.mention, inline=True)
        embed.add_field(name="Riot ID", value=f"`{account.name}#{account.tag}`", inline=True)
        embed.add_field(name="Регіон", value=f"`{region.upper()}`", inline=True)
        embed.add_field(name="PUUID", value=f"`{account.puuid}`", inline=False)

        roster_lines = [
            f"• <@{p['discord_id']}> — `{p['riot_name']}#{p['riot_tag']}` (`{p['region'].upper()}`)"
            for p in players
        ]
        status_note = (
            "🟢 Усі 3 гравці зареєстровані — авто-трекер активний!"
            if len(players) == 3
            else f"🟡 Зареєстровано гравців: **{len(players)}/3** (для авто-трекінгу потрібно рівно 3)."
        )
        embed.add_field(
            name=f"Поточний склад ({len(players)})",
            value="\n".join(roster_lines) + f"\n\n{status_note}",
            inline=False,
        )

        await interaction.followup.send(embed=embed)

    # ------------------------------------------------------------------
    # Слеш-команда: /check (примусова перевірка матчів)
    # ------------------------------------------------------------------

    @app_commands.command(
        name="check",
        description="Примусово перевірити останні рейтингові матчі тріо прямо зараз.",
    )
    @app_commands.checks.cooldown(1, 30.0)
    async def check(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)

        result = await self._run_match_check()

        if result.error:
            await interaction.followup.send(f"❌ {result.error}")
            return

        if result.players_count != 3:
            await interaction.followup.send(
                f"🟡 Зареєстровано гравців: **{result.players_count}/3**.\n"
                "Для перевірки матчів тріо зареєструйте всіх 3 гравців через `/setup_player`."
            )
            return

        if result.processed_matches:
            lines = [
                f"• **{m.map_name}** (`{m.rounds_won}:{m.rounds_lost}`) — `{m.trio_comp}`"
                for m in result.processed_matches
            ]
            embed = discord.Embed(
                title=f"✅ Знайдено та оброблено нових матчів тріо: {len(result.processed_matches)}",
                description=(
                    "\n".join(lines)
                    + f"\n\n📨 Пост-матч звіти надіслано в канал <#{self.bot.config.report_channel_id}>."
                ),
                color=discord.Color.green(),
            )
            await interaction.followup.send(embed=embed)
            return

        embed = discord.Embed(
            title="🔍 Перевірку завершено — нових матчів тріо немає",
            description=(
                f"Перевірено останніх Competitive-матчів: **{result.checked_matches}**\n"
                f"Із них зіграно у складі тріо (вже в БД): **{result.trio_matches_found}**"
            ),
            color=discord.Color.blurple(),
        )
        await interaction.followup.send(embed=embed)

    # ------------------------------------------------------------------
    # Спільна логіка перевірки та фоновий таск (інтервал: 1 хвилина)
    # ------------------------------------------------------------------

    async def _run_match_check(self) -> MatchCheckResult:
        """Виконує перевірку останніх Competitive-матчів тріо із захистом від паралельних запусків."""
        async with self._check_lock:
            result = MatchCheckResult()
            try:
                players = await self.bot.db.get_players()
                self._sync_registered_players_cache(players)
                result.players_count = len(players)
                if len(players) != 3:
                    logger.debug(
                        "Перевірку матчів пропущено: зареєстровано %d/3 гравців.",
                        len(players),
                    )
                    return result

                trio_puuids = {str(p["puuid"]) for p in players}
                anchor_player = players[0]
                region = str(anchor_player.get("region") or self.bot.config.region).lower()

                raw_matches = await self.bot.valorant_api.get_recent_competitive_matches(
                    region=region,
                    puuid=str(anchor_player["puuid"]),
                    size=5,
                )
                result.checked_matches = len(raw_matches)
                if not raw_matches:
                    return result

                # Попередній парсинг і фільтрація: тільки матчі тріо в одній команді
                candidate_matches: list[ParsedMatch] = []
                for raw in raw_matches:
                    parsed = self.bot.valorant_api.parse_trio_match(raw, trio_puuids)
                    if parsed is not None:
                        candidate_matches.append(parsed)

                result.trio_matches_found = len(candidate_matches)
                if not candidate_matches:
                    return result

                existing_ids = await self.bot.db.get_existing_match_ids(
                    [m.match_id for m in candidate_matches]
                )
                new_matches = [m for m in candidate_matches if m.match_id not in existing_ids]
                if not new_matches:
                    return result

                # Сортуємо хронологічно (від найстарішого до найновішого), щоб коректно формувати сесії
                new_matches.sort(key=lambda m: m.started_at)

                # Підтягуємо історію MMR для кожного з 3 гравців (один раз на цикл)
                mmr_by_player: dict[str, dict[str, int]] = {}
                for p in players:
                    puuid = str(p["puuid"])
                    p_region = str(p.get("region") or region).lower()
                    try:
                        mmr_by_player[puuid] = await self.bot.valorant_api.get_mmr_history(
                            region=p_region,
                            puuid=puuid,
                        )
                    except ValorantAPIError as exc:
                        logger.warning("Не вдалося отримати MMR history для %s: %s", puuid, exc)
                        mmr_by_player[puuid] = {}

                for match in new_matches:
                    await self._process_and_report_match(match, mmr_by_player)
                    result.processed_matches.append(match)

                return result

            except RateLimitExceededError:
                logger.warning("Трекер досяг rate-limit HenrikDev API; наступна спроба через 1 хв.")
                result.error = "HenrikDev API тимчасово обмежив запити (429). Спробуйте через хвилину."
                return result
            except ValorantAPIError as exc:
                logger.error("Помилка HenrikDev API у трекері: %s", exc)
                result.error = f"Помилка Valorant API: `{exc.message}`"
                return result
            except Exception as exc:
                logger.exception("Несподівана помилка під час перевірки матчів: %s", exc)
                result.error = "Сталася внутрішня помилка під час перевірки матчів."
                return result

    @tasks.loop(minutes=1)
    async def check_new_matches(self) -> None:
        """Періодично перевіряє нові Competitive-матчі тріо та надсилає звіти."""
        await self._run_match_check()

    @check_new_matches.before_loop
    async def before_check_new_matches(self) -> None:
        await self.bot.wait_until_ready()
        logger.info("Фоновий моніторинг матчів тріо запущено (інтервал: 1 хв).")

    # ------------------------------------------------------------------
    # Обробка одного нового матчу та побудова пост-матч Embed
    # ------------------------------------------------------------------

    async def _process_and_report_match(
        self,
        match: ParsedMatch,
        mmr_by_player: dict[str, dict[str, int]],
    ) -> None:
        """Зберігає новий матч у Supabase, оцінює втому та публікує Embed."""
        # Проставляємо RR change із MMR history
        for player_stat in match.trio_players:
            player_mmr = mmr_by_player.get(player_stat.puuid, {})
            player_stat.rr_change = int(player_mmr.get(match.match_id, 0))

        # Визначаємо session_id відносно попереднього збереженого матчу
        latest_match = await self.bot.db.get_latest_match()
        session_id = compute_session_id(match.started_at, latest_match)

        # Зберігаємо матч і статистику 3 гравців у Supabase
        match_db_dict = match.to_db_dict(session_id)
        stats_db_list = [p.to_db_dict(match.match_id) for p in match.trio_players]
        await self.bot.db.save_match_with_stats(match_db_dict, stats_db_list)
        logger.info(
            "Збережено новий матч тріо %s (%s %d:%d, сесія %s).",
            match.match_id,
            match.map_name,
            match.rounds_won,
            match.rounds_lost,
            session_id,
        )

        # Отримуємо оновлену статистику поточної сесії та базовий ACS для Elo Protection
        session_info = await self.bot.db.get_session_details(session_id=session_id)
        baseline_acs, baseline_count = await self.bot.db.get_baseline_trio_acs(
            exclude_session_id=session_id
        )

        fatigue_alert = FatigueAlert(
            triggered=False,
            consecutive_losses=0,
            session_avg_acs=0.0,
            baseline_avg_acs=baseline_acs,
            acs_drop_percent=0.0,
        )
        if session_info is not None:
            fatigue_alert = evaluate_fatigue_alert(
                consecutive_losses=int(session_info["consecutive_losses"]),
                session_avg_acs=float(session_info["session_avg_acs"]),
                baseline_avg_acs=baseline_acs,
                baseline_matches_count=baseline_count,
            )

        embed = self._build_match_report_embed(match, session_info, fatigue_alert)
        await self._send_report(embed)

    def _build_match_report_embed(
        self,
        match: ParsedMatch,
        session_info: Optional[dict[str, Any]],
        fatigue_alert: FatigueAlert,
    ) -> discord.Embed:
        """Формує пост-матч Discord Embed українською мовою."""
        if match.won:
            result_label = "🏆 ПЕРЕМОГА"
            color = discord.Color.brand_green()
        elif match.rounds_won == match.rounds_lost:
            result_label = "🤝 НІЧИЯ"
            color = discord.Color.gold()
        else:
            result_label = "💀 ПОРАЗКА"
            color = discord.Color.dark_red() if fatigue_alert.triggered else discord.Color.red()

        embed = discord.Embed(
            title=f"{result_label} | {match.map_name} — {match.rounds_won} : {match.rounds_lost}",
            description=f"**Зв'язка тріо:** `{match.trio_comp}`",
            color=color,
            timestamp=match.started_at,
        )

        # Розбивка по сторонах та пістолетки
        embed.add_field(
            name="⚔️ Атака (Attack)",
            value=f"**{match.attack_won}W – {match.attack_lost}L**",
            inline=True,
        )
        embed.add_field(
            name="🛡️ Захист (Defense)",
            value=f"**{match.defense_won}W – {match.defense_lost}L**",
            inline=True,
        )
        embed.add_field(
            name="🔫 Пістолетки",
            value=f"**{match.pistol_won} / 2**",
            inline=True,
        )

        # Таблиця по кожному з 3 гравців
        header = f"{'Гравець':<13} {'Агент':<9} {'K/D/A':<9} {'ACS':>4} {'HS%':>5} {'FB/FD':>5} {'RR':>4}"
        separator = "-" * len(header)
        rows = [header, separator]
        for p in match.trio_players:
            short_name = p.riot_name[:12]
            short_agent = p.agent[:8]
            kda = f"{p.kills}/{p.deaths}/{p.assists}"
            fbfd = f"{p.first_bloods}/{p.first_deaths}"
            rr_str = format_rr(p.rr_change)
            rows.append(
                f"{short_name:<13} {short_agent:<9} {kda:<9} {p.acs:>4} {p.hs_percent:>4.0f}% {fbfd:>5} {rr_str:>4}"
            )

        embed.add_field(
            name="📊 Статистика тріо",
            value="```text\n" + "\n".join(rows) + "\n```",
            inline=False,
        )

        # Статус поточної сесії
        if session_info is not None:
            game_num = session_info["games_count"]
            wins = session_info["wins"]
            losses = session_info["losses"]
            avg_rr_delta = format_rr(session_info["avg_player_rr_delta"])
            per_player_str = " | ".join(
                f"{item['name'].split('#')[0]}: **{format_rr(item['rr_delta'])}**"
                for item in session_info["per_player_rr"]
            )
            session_text = (
                f"🎮 Гра в сесії: **#{game_num}** ({wins}W – {losses}L)\n"
                f"📈 Середня дельта RR за вечір: **{avg_rr_delta} RR**\n"
                f"👥 По гравцях: {per_player_str}"
            )
            embed.add_field(name="⏱️ Статус сесії", value=session_text, inline=False)

        # Детектор втоми (Elo Protection)
        if fatigue_alert.triggered:
            embed.add_field(
                name="🚨 ELO PROTECTION — ПОПЕРЕДЖЕННЯ ПРО ВТОМУ",
                value=(
                    f"🔴 **Виявлено просідання форми тріо!**\n"
                    f"• Серія поразок у сесії: **{fatigue_alert.consecutive_losses} поспіль**\n"
                    f"• Середній ACS сесії: **{fatigue_alert.session_avg_acs:.0f}** "
                    f"(базовий: **{fatigue_alert.baseline_avg_acs:.0f}**, падіння на **{fatigue_alert.acs_drop_percent:.1f}%**)\n"
                    f"🛑 **Рекомендація:** зробіть перерву або завершіть рейтингову сесію, щоб зберегти ELO!"
                ),
                inline=False,
            )

        embed.set_footer(text=f"Match ID: {match.match_id}")
        return embed

    async def _get_report_channel(self) -> Optional[discord.TextChannel | discord.Thread]:
        """Повертає текстовий канал або гілку для звітів REPORT_CHANNEL_ID."""
        channel_id = self.bot.config.report_channel_id
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.DiscordException as exc:
                logger.error("Не вдалося знайти канал звітів %d: %s", channel_id, exc)
                return None

        if isinstance(channel, (discord.TextChannel, discord.Thread)):
            return channel

        logger.error("Канал %d не підтримує надсилання текстових повідомлень.", channel_id)
        return None

    async def _send_report(self, embed: discord.Embed) -> None:
        """Надсилає пост-матч Embed у канал REPORT_CHANNEL_ID."""
        channel = await self._get_report_channel()
        if channel is not None:
            await channel.send(embed=embed)


async def setup(bot: ValorantBot) -> None:
    await bot.add_cog(TrackerCog(bot))
