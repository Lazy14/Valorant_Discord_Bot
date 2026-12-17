"""Асинхронний клієнт для HenrikDev Unofficial Valorant API (v2/v3/v4)."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import quote

import aiohttp

logger = logging.getLogger(__name__)

BASE_URL = "https://api.henrikdev.xyz"


class ValorantAPIError(Exception):
    """Загальна помилка при зверненні до HenrikDev API."""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class PlayerNotFoundError(ValorantAPIError):
    """Гравця з таким Riot ID не знайдено."""


class RateLimitExceededError(ValorantAPIError):
    """Перевищено ліміт запитів (HTTP 429) навіть після повторних спроб."""


@dataclass(slots=True)
class AccountInfo:
    """Базова інформація про акаунт гравця."""

    puuid: str
    name: str
    tag: str
    region: str


@dataclass(slots=True)
class ParsedPlayerStats:
    """Розрахована статистика одного гравця тріо за матч."""

    puuid: str
    riot_name: str
    riot_tag: str
    team: str
    agent: str
    acs: int
    kills: int
    deaths: int
    assists: int
    hs_percent: float
    first_bloods: int
    first_deaths: int
    rr_change: int = 0

    def to_db_dict(self, match_id: str) -> dict[str, Any]:
        """Конвертує запис у словник для таблиці player_match_stats."""
        return {
            "match_id": match_id,
            "puuid": self.puuid,
            "agent": self.agent,
            "acs": self.acs,
            "kills": self.kills,
            "deaths": self.deaths,
            "assists": self.assists,
            "hs_percent": self.hs_percent,
            "first_bloods": self.first_bloods,
            "first_deaths": self.first_deaths,
            "rr_change": self.rr_change,
        }


@dataclass(slots=True)
class ParsedMatch:
    """Нормалізовані дані рейтингового матчу тріо."""

    match_id: str
    map_name: str
    started_at: datetime
    game_length_ms: int
    trio_team: str
    won: bool
    rounds_won: int
    rounds_lost: int
    attack_won: int
    attack_lost: int
    defense_won: int
    defense_lost: int
    pistol_won: int
    trio_comp: str
    trio_players: list[ParsedPlayerStats]

    def to_db_dict(self, session_id: str) -> dict[str, Any]:
        """Конвертує матч у словник для таблиці matches."""
        return {
            "match_id": self.match_id,
            "map_name": self.map_name,
            "started_at": self.started_at.isoformat(),
            "won": self.won,
            "rounds_won": self.rounds_won,
            "rounds_lost": self.rounds_lost,
            "attack_won": self.attack_won,
            "attack_lost": self.attack_lost,
            "defense_won": self.defense_won,
            "defense_lost": self.defense_lost,
            "pistol_won": self.pistol_won,
            "trio_comp": self.trio_comp,
            "session_id": session_id,
        }


class ValorantAPIClient:
    """Асинхронний HTTP-клієнт для HenrikDev API з обробкою 429 та ретраями."""

    def __init__(self, api_key: str, max_retries: int = 3) -> None:
        self._api_key = api_key
        self._max_retries = max_retries
        self._session: Optional[aiohttp.ClientSession] = None

    async def start(self) -> None:
        """Створює спільну aiohttp-сесію."""
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=20)
            headers = {
                "Authorization": self._api_key,
                "Accept": "application/json",
                "User-Agent": "ValorantTrioAnalyticsBot/1.0",
            }
            self._session = aiohttp.ClientSession(timeout=timeout, headers=headers)

    async def close(self) -> None:
        """Закриває HTTP-сесію."""
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    async def _request(
        self,
        path: str,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Виконує GET-запит з експоненційним backoff при 429 та тимчасових 5xx."""
        await self.start()
        assert self._session is not None
        url = f"{BASE_URL}{path}"

        for attempt in range(self._max_retries + 1):
            try:
                async with self._session.get(url, params=params) as resp:
                    status = resp.status
                    try:
                        payload = await resp.json(content_type=None)
                    except Exception:
                        payload = {"raw_text": await resp.text()}

                    if status == 200:
                        return payload if isinstance(payload, dict) else {"data": payload}

                    if status == 429:
                        if attempt >= self._max_retries:
                            raise RateLimitExceededError(
                                "HenrikDev API повернув 429 Too Many Requests після всіх спроб.",
                                status=429,
                            )
                        retry_after = self._extract_retry_delay(resp.headers, attempt)
                        logger.warning(
                            "HenrikDev API rate limit (429) на %s. Очікування %.1f с (спроба %d/%d).",
                            path,
                            retry_after,
                            attempt + 1,
                            self._max_retries,
                        )
                        await asyncio.sleep(retry_after)
                        continue

                    if status == 404:
                        raise PlayerNotFoundError(
                            self._extract_error_message(payload, "Ресурс або гравця не знайдено."),
                            status=404,
                        )

                    if status in (401, 403):
                        raise ValorantAPIError(
                            "Помилка авторизації HenrikDev API (401/403). Перевірте HENRIK_API_KEY.",
                            status=status,
                        )

                    if status >= 500 and attempt < self._max_retries:
                        delay = 2.0 * (attempt + 1)
                        logger.warning(
                            "HenrikDev API повернув %d на %s. Повтор через %.1f с.",
                            status,
                            path,
                            delay,
                        )
                        await asyncio.sleep(delay)
                        continue

                    raise ValorantAPIError(
                        self._extract_error_message(payload, f"HTTP помилка {status}"),
                        status=status,
                    )

            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                if attempt >= self._max_retries:
                    raise ValorantAPIError(f"Мережева помилка HenrikDev API: {exc}") from exc
                delay = 2.0 * (attempt + 1)
                logger.warning("Мережева помилка (%s). Повтор через %.1f с.", exc, delay)
                await asyncio.sleep(delay)

        raise ValorantAPIError("Не вдалося виконати запит до HenrikDev API.")

    @staticmethod
    def _extract_retry_delay(headers: Any, attempt: int) -> float:
        """Визначає паузу перед повтором з заголовків rate-limit або за backoff."""
        for header_name in ("Retry-After", "x-ratelimit-reset"):
            raw = headers.get(header_name)
            if raw:
                try:
                    val = float(raw)
                    if 0 < val <= 120:
                        return val + 0.5
                except ValueError:
                    pass
        return float(min(30, 3 * (2**attempt)))

    @staticmethod
    def _extract_error_message(payload: Any, fallback: str) -> str:
        """Дістає зрозумілий текст помилки з JSON-відповіді HenrikDev."""
        if isinstance(payload, dict):
            errors = payload.get("errors")
            if isinstance(errors, list) and errors:
                first = errors[0]
                if isinstance(first, dict) and first.get("message"):
                    return str(first["message"])
            if payload.get("message"):
                return str(payload["message"])
        return fallback

    # ------------------------------------------------------------------
    # Публічні методи API
    # ------------------------------------------------------------------

    async def get_account(self, riot_name: str, riot_tag: str) -> AccountInfo:
        """Отримує PUUID та регіон гравця за Riot Name + Tag (v2 endpoint)."""
        encoded_name = quote(riot_name.strip(), safe="")
        encoded_tag = quote(riot_tag.strip(), safe="")
        payload = await self._request(f"/valorant/v2/account/{encoded_name}/{encoded_tag}")
        data = payload.get("data")
        if not isinstance(data, dict) or not data.get("puuid"):
            raise PlayerNotFoundError(
                f"Гравця {riot_name}#{riot_tag} не знайдено в базі Riot.",
                status=404,
            )
        return AccountInfo(
            puuid=str(data["puuid"]),
            name=str(data.get("name") or riot_name),
            tag=str(data.get("tag") or riot_tag),
            region=str(data.get("region") or "eu").lower(),
        )

    async def get_recent_competitive_matches(
        self,
        region: str,
        puuid: str,
        size: int = 5,
        platform: str = "pc",
    ) -> list[dict[str, Any]]:
        """Повертає останні Competitive-матчі гравця (v4 з автоматичним fallback на v3)."""
        params = {"mode": "competitive", "size": str(size)}
        try:
            payload = await self._request(
                f"/valorant/v4/by-puuid/matches/{region.lower()}/{platform}/{puuid}",
                params=params,
            )
        except ValorantAPIError as exc:
            if exc.status in (404, 410, 501):
                logger.info("v4 matches недоступний (%d), перемикання на v3.", exc.status)
                payload = await self._request(
                    f"/valorant/v3/by-puuid/matches/{region.lower()}/{puuid}",
                    params=params,
                )
            else:
                raise

        data = payload.get("data")
        return list(data) if isinstance(data, list) else []

    async def get_mmr_history(
        self,
        region: str,
        puuid: str,
        platform: str = "pc",
    ) -> dict[str, int]:
        """Повертає словник {match_id: rr_change} з історії MMR гравця (v2/v1)."""
        try:
            payload = await self._request(
                f"/valorant/v2/by-puuid/mmr-history/{region.lower()}/{platform}/{puuid}"
            )
        except ValorantAPIError as exc:
            if exc.status in (404, 410, 501):
                payload = await self._request(
                    f"/valorant/v1/by-puuid/mmr-history/{region.lower()}/{puuid}"
                )
            else:
                raise

        raw_data = payload.get("data")
        if isinstance(raw_data, dict):
            entries = raw_data.get("history") or []
        elif isinstance(raw_data, list):
            entries = raw_data
        else:
            entries = []

        result: dict[str, int] = {}
        for item in entries:
            if not isinstance(item, dict):
                continue
            match_id = item.get("match_id")
            if not match_id:
                continue
            rr_delta = item.get("last_change")
            if rr_delta is None:
                rr_delta = item.get("mmr_change_to_last_game", 0)
            try:
                result[str(match_id)] = int(rr_delta or 0)
            except (TypeError, ValueError):
                result[str(match_id)] = 0
        return result

    # ------------------------------------------------------------------
    # Парсинг матчу (підтримка v4 та v3 структур)
    # ------------------------------------------------------------------

    @staticmethod
    def _is_attack_side(team: str, round_idx: int) -> bool:
        """У Riot Valorant API команда Red починає в Атаці (раунди 0-11), Blue — у Захисті."""
        team_lower = team.lower()
        if round_idx < 12:
            return team_lower == "red"
        if round_idx < 24:
            return team_lower == "blue"
        # Овертайм: сторони міняються щораунду (24 -> Red Attack, 25 -> Red Defense, ...)
        is_red_attack = (round_idx - 24) % 2 == 0
        return (team_lower == "red") if is_red_attack else (team_lower == "blue")

    @staticmethod
    def _extract_first_bloods_and_deaths(raw_match: dict[str, Any]) -> tuple[dict[str, int], dict[str, int]]:
        """Рахує First Bloods та First Deaths по кожному раунду (для v4 і v3)."""
        fb_counts: dict[str, int] = defaultdict(int)
        fd_counts: dict[str, int] = defaultdict(int)

        # Варіант 1: v4 має плоский масив kills на верхньому рівні
        top_kills = raw_match.get("kills")
        if isinstance(top_kills, list) and top_kills:
            kills_by_round: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for kill in top_kills:
                if isinstance(kill, dict) and kill.get("round") is not None:
                    kills_by_round[int(kill["round"])].append(kill)

            for round_kills in kills_by_round.values():
                first_kill = min(
                    round_kills,
                    key=lambda k: int(k.get("time_in_round_in_ms") or k.get("kill_time_in_round") or 10**9),
                )
                killer = first_kill.get("killer")
                victim = first_kill.get("victim")
                killer_puuid = killer.get("puuid") if isinstance(killer, dict) else first_kill.get("killer_puuid")
                victim_puuid = victim.get("puuid") if isinstance(victim, dict) else first_kill.get("victim_puuid")
                if killer_puuid:
                    fb_counts[str(killer_puuid)] += 1
                if victim_puuid:
                    fd_counts[str(victim_puuid)] += 1
            return fb_counts, fd_counts

        # Варіант 2: v3 зберігає kill_events всередині rounds[*].player_stats[*]
        for rnd in raw_match.get("rounds") or []:
            if not isinstance(rnd, dict):
                continue
            round_events: list[dict[str, Any]] = []
            for p_stat in rnd.get("player_stats") or []:
                if isinstance(p_stat, dict):
                    for ev in p_stat.get("kill_events") or []:
                        if isinstance(ev, dict):
                            round_events.append(ev)
            if not round_events:
                continue
            first_ev = min(
                round_events,
                key=lambda e: int(e.get("kill_time_in_round") or e.get("time_in_round_in_ms") or 10**9),
            )
            killer_puuid = first_ev.get("killer_puuid")
            victim_puuid = first_ev.get("victim_puuid")
            if killer_puuid:
                fb_counts[str(killer_puuid)] += 1
            if victim_puuid:
                fd_counts[str(victim_puuid)] += 1

        return fb_counts, fd_counts

    @classmethod
    def parse_trio_match(
        cls,
        raw_match: dict[str, Any],
        trio_puuids: set[str],
        rr_by_puuid: Optional[dict[str, int]] = None,
    ) -> Optional[ParsedMatch]:
        """
        Парсить сирий матч HenrikDev (v4 або v3) і застосовує фільтр тріо.
        Повертає None, якщо матч не Competitive або не всі 3 гравці в одній команді.
        """
        if len(trio_puuids) != 3:
            return None

        metadata = raw_match.get("metadata")
        if not isinstance(metadata, dict):
            return None

        # Перевірка режиму Competitive
        queue = metadata.get("queue")
        if isinstance(queue, dict):
            queue_id = str(queue.get("id") or queue.get("name") or "").lower()
        else:
            queue_id = str(metadata.get("mode_id") or metadata.get("mode") or "").lower()
        if "competitive" not in queue_id:
            return None

        match_id = str(metadata.get("match_id") or metadata.get("matchid") or "")
        if not match_id:
            return None

        # Назва карти
        raw_map = metadata.get("map")
        map_name = str(raw_map.get("name") if isinstance(raw_map, dict) else raw_map or "Unknown")

        # Час початку матчу
        raw_started_at = metadata.get("started_at")
        if isinstance(raw_started_at, str) and raw_started_at:
            started_at = datetime.fromisoformat(raw_started_at.replace("Z", "+00:00"))
            if started_at.tzinfo is None:
                started_at = started_at.replace(tzinfo=timezone.utc)
        else:
            game_start = int(metadata.get("game_start") or 0)
            started_at = datetime.fromtimestamp(game_start, tz=timezone.utc)

        # Тривалість матчу в мс
        raw_length = metadata.get("game_length_in_ms")
        if raw_length is None:
            raw_length = metadata.get("game_length") or 0
            game_length_ms = int(raw_length) * 1000 if int(raw_length) < 100_000 else int(raw_length)
        else:
            game_length_ms = int(raw_length)

        # Список гравців (v4 -> list, v3 -> dict.all_players)
        raw_players = raw_match.get("players")
        if isinstance(raw_players, dict):
            players_list = raw_players.get("all_players") or []
        elif isinstance(raw_players, list):
            players_list = raw_players
        else:
            players_list = []

        trio_raw: list[dict[str, Any]] = [
            p for p in players_list if isinstance(p, dict) and str(p.get("puuid", "")) in trio_puuids
        ]
        if len(trio_raw) != 3:
            return None

        # Перевірка, що всі 3 гравці були в ОДНІЙ команді
        teams_set = {
            str(p.get("team_id") or p.get("team") or "").strip().lower()
            for p in trio_raw
        }
        if len(teams_set) != 1 or "" in teams_set:
            return None
        trio_team = next(iter(teams_set))  # "red" або "blue"

        # Рахунок та перемога/поразка
        won = False
        rounds_won = 0
        rounds_lost = 0
        raw_teams = raw_match.get("teams")
        if isinstance(raw_teams, list):
            for t in raw_teams:
                if isinstance(t, dict) and str(t.get("team_id", "")).lower() == trio_team:
                    won = bool(t.get("won", False))
                    rounds_info = t.get("rounds") or {}
                    rounds_won = int(rounds_info.get("won", 0))
                    rounds_lost = int(rounds_info.get("lost", 0))
                    break
        elif isinstance(raw_teams, dict):
            t_info = raw_teams.get(trio_team) or raw_teams.get(trio_team.capitalize()) or {}
            won = bool(t_info.get("has_won", False))
            rounds_won = int(t_info.get("rounds_won", 0))
            rounds_lost = int(t_info.get("rounds_lost", 0))

        # Ігноруємо ремейки (матчі з <= 2 зіграними раундами)
        if (rounds_won + rounds_lost) <= 2:
            return None

        # Розбивка по сторонах (Attack vs Defense) та пістолетки
        attack_won = 0
        attack_lost = 0
        defense_won = 0
        defense_lost = 0
        pistol_won = 0

        rounds_list = raw_match.get("rounds") or []
        for idx, rnd in enumerate(rounds_list):
            if not isinstance(rnd, dict):
                continue
            round_idx = int(rnd["id"]) if rnd.get("id") is not None else idx
            winning_team = str(rnd.get("winning_team") or "").strip().lower()
            if not winning_team:
                continue

            on_attack = cls._is_attack_side(trio_team, round_idx)
            round_won = winning_team == trio_team

            if on_attack:
                if round_won:
                    attack_won += 1
                else:
                    attack_lost += 1
            else:
                if round_won:
                    defense_won += 1
                else:
                    defense_lost += 1

            if round_idx in (0, 12) and round_won:
                pistol_won += 1

        total_rounds = max(1, rounds_won + rounds_lost, len(rounds_list))
        fb_counts, fd_counts = cls._extract_first_bloods_and_deaths(raw_match)
        rr_lookup = rr_by_puuid or {}

        trio_stats: list[ParsedPlayerStats] = []
        for p in trio_raw:
            puuid = str(p["puuid"])
            raw_agent = p.get("agent")
            agent = str(
                raw_agent.get("name")
                if isinstance(raw_agent, dict)
                else (raw_agent or p.get("character") or "Unknown")
            )
            stats = p.get("stats") or {}
            score = int(stats.get("score") or 0)
            kills = int(stats.get("kills") or 0)
            deaths = int(stats.get("deaths") or 0)
            assists = int(stats.get("assists") or 0)
            headshots = int(stats.get("headshots") or 0)
            bodyshots = int(stats.get("bodyshots") or 0)
            legshots = int(stats.get("legshots") or 0)

            total_shots = headshots + bodyshots + legshots
            hs_percent = round((headshots / total_shots) * 100.0, 1) if total_shots > 0 else 0.0
            acs = round(score / total_rounds)

            trio_stats.append(
                ParsedPlayerStats(
                    puuid=puuid,
                    riot_name=str(p.get("name") or ""),
                    riot_tag=str(p.get("tag") or ""),
                    team=trio_team,
                    agent=agent,
                    acs=acs,
                    kills=kills,
                    deaths=deaths,
                    assists=assists,
                    hs_percent=hs_percent,
                    first_bloods=fb_counts.get(puuid, 0),
                    first_deaths=fd_counts.get(puuid, 0),
                    rr_change=int(rr_lookup.get(puuid, 0)),
                )
            )

        # Сортуємо за ACS для красивого відображення в таблиці
        trio_stats.sort(key=lambda x: x.acs, reverse=True)
        trio_comp = ", ".join(sorted(p.agent for p in trio_stats))

        return ParsedMatch(
            match_id=match_id,
            map_name=map_name,
            started_at=started_at,
            game_length_ms=game_length_ms,
            trio_team=trio_team,
            won=won,
            rounds_won=rounds_won,
            rounds_lost=rounds_lost,
            attack_won=attack_won,
            attack_lost=attack_lost,
            defense_won=defense_won,
            defense_lost=defense_lost,
            pistol_won=pistol_won,
            trio_comp=trio_comp,
            trio_players=trio_stats,
        )
