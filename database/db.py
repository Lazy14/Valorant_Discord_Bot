"""Асинхронний клієнт-обгортка для роботи з Supabase (PostgreSQL)."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Optional

from supabase import AsyncClient, acreate_client

logger = logging.getLogger(__name__)


def parse_iso_timestamp(value: str | datetime) -> datetime:
    """Безпечно парсить ISO-8601 рядок із Supabase в timezone-aware datetime (UTC)."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    normalized = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class Database:
    """Клас для CRUD-операцій та аналітичних агрегацій у Supabase."""

    def __init__(self, url: str, key: str) -> None:
        self._url = url
        self._key = key
        self._client: Optional[AsyncClient] = None

    @property
    def client(self) -> AsyncClient:
        if self._client is None:
            raise RuntimeError("Клієнт Supabase не ініціалізовано. Викличте await db.connect().")
        return self._client

    async def connect(self) -> None:
        """Ініціалізує асинхронний клієнт Supabase."""
        self._client = await acreate_client(self._url, self._key)
        logger.info("Успішно підключено до Supabase.")

    async def close(self) -> None:
        """Коректно закриває внутрішню HTTP-сесію клієнта Supabase (якщо доступна)."""
        if self._client is not None:
            try:
                if hasattr(self._client, "postgrest") and hasattr(self._client.postgrest, "aclose"):
                    await self._client.postgrest.aclose()
            except Exception as exc:  # pragma: no cover
                logger.debug("Помилка при закритті клієнта Supabase: %s", exc)
            finally:
                self._client = None

    # ------------------------------------------------------------------
    # Гравці (players)
    # ------------------------------------------------------------------

    async def upsert_player(
        self,
        discord_id: int,
        riot_name: str,
        riot_tag: str,
        puuid: str,
        region: str,
    ) -> dict[str, Any]:
        """Додає або оновлює гравця тріо в таблиці players."""
        payload = {
            "discord_id": discord_id,
            "riot_name": riot_name,
            "riot_tag": riot_tag,
            "puuid": puuid,
            "region": region.lower(),
        }
        response = (
            await self.client.table("players")
            .upsert(payload, on_conflict="discord_id")
            .execute()
        )
        return response.data[0] if response.data else payload

    async def get_players(self) -> list[dict[str, Any]]:
        """Повертає список усіх зареєстрованих гравців."""
        response = await self.client.table("players").select("*").order("discord_id").execute()
        return list(response.data or [])

    # ------------------------------------------------------------------
    # Матчі та статистика гравців (matches, player_match_stats)
    # ------------------------------------------------------------------

    async def match_exists(self, match_id: str) -> bool:
        """Перевіряє, чи вже збережено матч у базі даних."""
        response = (
            await self.client.table("matches")
            .select("match_id")
            .eq("match_id", match_id)
            .limit(1)
            .execute()
        )
        return bool(response.data)

    async def get_existing_match_ids(self, match_ids: list[str]) -> set[str]:
        """Повертає підмножину match_id, які вже є в базі даних."""
        if not match_ids:
            return set()
        response = (
            await self.client.table("matches")
            .select("match_id")
            .in_("match_id", match_ids)
            .execute()
        )
        return {row["match_id"] for row in (response.data or [])}

    async def get_latest_match(self) -> Optional[dict[str, Any]]:
        """Повертає останній зіграний матч тріо."""
        response = (
            await self.client.table("matches")
            .select("*")
            .order("started_at", desc=True)
            .limit(1)
            .execute()
        )
        return response.data[0] if response.data else None

    async def save_match_with_stats(
        self,
        match_data: dict[str, Any],
        player_stats: list[dict[str, Any]],
    ) -> None:
        """Зберігає матч і статистику 3 гравців у Supabase."""
        await (
            self.client.table("matches")
            .upsert(match_data, on_conflict="match_id")
            .execute()
        )
        if player_stats:
            await (
                self.client.table("player_match_stats")
                .upsert(player_stats, on_conflict="match_id,puuid")
                .execute()
            )

    async def get_all_matches(
        self,
        map_name: Optional[str] = None,
        ascending: bool = True,
    ) -> list[dict[str, Any]]:
        """Отримує всі матчі (опціонально відфільтровані за картою)."""
        query = self.client.table("matches").select("*")
        if map_name:
            query = query.ilike("map_name", map_name.strip())
        query = query.order("started_at", desc=not ascending)
        response = await query.execute()
        return list(response.data or [])

    async def get_matches_by_session(self, session_id: str) -> list[dict[str, Any]]:
        """Повертає всі матчі конкретної сесії в хронологічному порядку."""
        response = (
            await self.client.table("matches")
            .select("*")
            .eq("session_id", session_id)
            .order("started_at", desc=False)
            .execute()
        )
        return list(response.data or [])

    async def get_player_stats_for_matches(self, match_ids: list[str]) -> list[dict[str, Any]]:
        """Повертає записи статистики гравців для переданого списку match_id."""
        if not match_ids:
            return []
        response = (
            await self.client.table("player_match_stats")
            .select("*")
            .in_("match_id", match_ids)
            .execute()
        )
        return list(response.data or [])

    async def get_all_player_stats(self) -> list[dict[str, Any]]:
        """Повертає всю таблицю player_match_stats для глобальних агрегацій."""
        response = await self.client.table("player_match_stats").select("*").execute()
        return list(response.data or [])

    # ------------------------------------------------------------------
    # Аналітичні агрегації
    # ------------------------------------------------------------------

    async def get_trio_stats(self, map_name: Optional[str] = None) -> dict[str, Any]:
        """Агрегує загальну статистику тріо або статистику по конкретній карті."""
        matches = await self.get_all_matches(map_name=map_name, ascending=True)
        if not matches:
            return {"total_matches": 0}

        match_ids = [m["match_id"] for m in matches]
        stats = await self.get_player_stats_for_matches(match_ids)

        total_matches = len(matches)
        wins = sum(1 for m in matches if m["won"])
        losses = total_matches - wins
        winrate = (wins / total_matches) * 100.0

        atk_won = sum(int(m["attack_won"]) for m in matches)
        atk_lost = sum(int(m["attack_lost"]) for m in matches)
        def_won = sum(int(m["defense_won"]) for m in matches)
        def_lost = sum(int(m["defense_lost"]) for m in matches)
        pistols_won = sum(int(m["pistol_won"]) for m in matches)
        total_pistols = total_matches * 2

        atk_total = atk_won + atk_lost
        def_total = def_won + def_lost

        attack_wr = (atk_won / atk_total * 100.0) if atk_total > 0 else 0.0
        defense_wr = (def_won / def_total * 100.0) if def_total > 0 else 0.0
        pistol_wr = (pistols_won / total_pistols * 100.0) if total_pistols > 0 else 0.0

        avg_acs = (
            sum(int(s["acs"]) for s in stats) / len(stats)
            if stats
            else 0.0
        )

        # Розбивка по картах для визначення найкращих / найгірших
        per_map: dict[str, dict[str, Any]] = {}
        for m in matches:
            m_name = m["map_name"]
            entry = per_map.setdefault(
                m_name,
                {
                    "map_name": m_name,
                    "games": 0,
                    "wins": 0,
                    "losses": 0,
                    "attack_won": 0,
                    "attack_lost": 0,
                    "defense_won": 0,
                    "defense_lost": 0,
                },
            )
            entry["games"] += 1
            if m["won"]:
                entry["wins"] += 1
            else:
                entry["losses"] += 1
            entry["attack_won"] += int(m["attack_won"])
            entry["attack_lost"] += int(m["attack_lost"])
            entry["defense_won"] += int(m["defense_won"])
            entry["defense_lost"] += int(m["defense_lost"])

        map_list: list[dict[str, Any]] = []
        for entry in per_map.values():
            entry["winrate"] = (entry["wins"] / entry["games"]) * 100.0
            map_list.append(entry)

        # Сортуємо за вінрейтом, а при рівності — за кількістю ігор
        best_maps = sorted(map_list, key=lambda x: (x["winrate"], x["games"]), reverse=True)
        worst_maps = sorted(map_list, key=lambda x: (x["winrate"], -x["games"]))

        return {
            "total_matches": total_matches,
            "wins": wins,
            "losses": losses,
            "winrate": winrate,
            "attack_won": atk_won,
            "attack_lost": atk_lost,
            "attack_wr": attack_wr,
            "defense_won": def_won,
            "defense_lost": def_lost,
            "defense_wr": defense_wr,
            "pistols_won": pistols_won,
            "total_pistols": total_pistols,
            "pistol_wr": pistol_wr,
            "avg_trio_acs": avg_acs,
            "best_maps": best_maps,
            "worst_maps": worst_maps,
        }

    async def get_comp_stats(self, map_name: str) -> list[dict[str, Any]]:
        """Повертає рейтинг зв'язок з 3 агентів на конкретній карті."""
        matches = await self.get_all_matches(map_name=map_name, ascending=True)
        if not matches:
            return []

        comps: dict[str, dict[str, Any]] = {}
        for m in matches:
            comp_key = m["trio_comp"]
            entry = comps.setdefault(
                comp_key,
                {
                    "trio_comp": comp_key,
                    "games": 0,
                    "wins": 0,
                    "losses": 0,
                    "attack_won": 0,
                    "attack_lost": 0,
                    "defense_won": 0,
                    "defense_lost": 0,
                },
            )
            entry["games"] += 1
            if m["won"]:
                entry["wins"] += 1
            else:
                entry["losses"] += 1
            entry["attack_won"] += int(m["attack_won"])
            entry["attack_lost"] += int(m["attack_lost"])
            entry["defense_won"] += int(m["defense_won"])
            entry["defense_lost"] += int(m["defense_lost"])

        result: list[dict[str, Any]] = []
        for entry in comps.values():
            entry["winrate"] = (entry["wins"] / entry["games"]) * 100.0
            atk_total = entry["attack_won"] + entry["attack_lost"]
            def_total = entry["defense_won"] + entry["defense_lost"]
            entry["attack_wr"] = (entry["attack_won"] / atk_total * 100.0) if atk_total else 0.0
            entry["defense_wr"] = (entry["defense_won"] / def_total * 100.0) if def_total else 0.0
            result.append(entry)

        # Пріоритет: вищий вінрейт, при рівності — більше ігор
        result.sort(key=lambda x: (x["winrate"], x["games"]), reverse=True)
        return result

    async def get_baseline_trio_acs(
        self,
        exclude_session_id: Optional[str] = None,
    ) -> tuple[float, int]:
        """Повертає базовий середній ACS тріо та кількість матчів поза поточною сесією."""
        all_matches = await self.get_all_matches(ascending=True)
        baseline_match_ids = [
            m["match_id"]
            for m in all_matches
            if exclude_session_id is None or m["session_id"] != exclude_session_id
        ]
        if not baseline_match_ids:
            return 0.0, 0

        stats = await self.get_player_stats_for_matches(baseline_match_ids)
        if not stats:
            return 0.0, 0

        avg_acs = sum(int(s["acs"]) for s in stats) / len(stats)
        return avg_acs, len(baseline_match_ids)

    async def get_session_details(
        self,
        session_id: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Повертає детальну аналітику по конкретній або останній ігровій сесії."""
        if session_id is None:
            latest = await self.get_latest_match()
            if latest is None:
                return None
            session_id = latest["session_id"]

        matches = await self.get_matches_by_session(session_id)
        if not matches:
            return None

        match_ids = [m["match_id"] for m in matches]
        stats = await self.get_player_stats_for_matches(match_ids)
        players = await self.get_players()
        player_map = {p["puuid"]: f"{p['riot_name']}#{p['riot_tag']}" for p in players}

        stats_by_match: dict[str, list[dict[str, Any]]] = defaultdict(list)
        rr_by_player: dict[str, int] = defaultdict(int)
        for s in stats:
            stats_by_match[s["match_id"]].append(s)
            rr_by_player[s["puuid"]] += int(s["rr_change"])

        game_timeline: list[dict[str, Any]] = []
        wins = 0
        consecutive_losses = 0

        for idx, m in enumerate(matches, start=1):
            m_stats = stats_by_match.get(m["match_id"], [])
            trio_avg_acs = (
                sum(int(s["acs"]) for s in m_stats) / len(m_stats)
                if m_stats
                else 0.0
            )
            avg_rr = (
                sum(int(s["rr_change"]) for s in m_stats) / len(m_stats)
                if m_stats
                else 0.0
            )
            if m["won"]:
                wins += 1
                consecutive_losses = 0
            else:
                consecutive_losses += 1

            game_timeline.append(
                {
                    "game_number": idx,
                    "match_id": m["match_id"],
                    "map_name": m["map_name"],
                    "won": m["won"],
                    "score": f"{m['rounds_won']}:{m['rounds_lost']}",
                    "started_at": parse_iso_timestamp(m["started_at"]),
                    "trio_avg_acs": trio_avg_acs,
                    "avg_rr_change": avg_rr,
                    "player_stats": m_stats,
                }
            )

        total_games = len(matches)
        losses = total_games - wins
        session_avg_acs = (
            sum(g["trio_avg_acs"] for g in game_timeline) / total_games
            if total_games > 0
            else 0.0
        )
        avg_player_rr_delta = (
            sum(rr_by_player.values()) / len(rr_by_player)
            if rr_by_player
            else 0.0
        )
        total_trio_rr_delta = sum(rr_by_player.values())

        per_player_rr = [
            {"name": player_map.get(puuid, puuid[:8]), "rr_delta": delta}
            for puuid, delta in rr_by_player.items()
        ]

        return {
            "session_id": session_id,
            "games_count": total_games,
            "wins": wins,
            "losses": losses,
            "winrate": (wins / total_games) * 100.0,
            "consecutive_losses": consecutive_losses,
            "session_avg_acs": session_avg_acs,
            "avg_player_rr_delta": avg_player_rr_delta,
            "total_trio_rr_delta": total_trio_rr_delta,
            "per_player_rr": per_player_rr,
            "started_at": game_timeline[0]["started_at"],
            "last_match_at": game_timeline[-1]["started_at"],
            "games": game_timeline,
        }

    async def get_fatigue_breakdown(self) -> dict[str, Any]:
        """Рахує вінрейт і середній ACS тріо за номером катки в сесії (1-2, 3-4, 5+)."""
        matches = await self.get_all_matches(ascending=True)
        if not matches:
            return {"total_matches": 0, "total_sessions": 0, "buckets": {}}

        all_stats = await self.get_all_player_stats()
        acs_by_match: dict[str, list[int]] = defaultdict(list)
        for s in all_stats:
            acs_by_match[s["match_id"]].append(int(s["acs"]))

        sessions: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for m in matches:
            sessions[m["session_id"]].append(m)

        buckets: dict[str, dict[str, Any]] = {
            "1–2 гра": {"games": 0, "wins": 0, "acs_values": []},
            "3–4 гра": {"games": 0, "wins": 0, "acs_values": []},
            "5+ гра": {"games": 0, "wins": 0, "acs_values": []},
        }

        for session_matches in sessions.values():
            session_matches.sort(key=lambda x: parse_iso_timestamp(x["started_at"]))
            for idx, m in enumerate(session_matches, start=1):
                if idx <= 2:
                    key = "1–2 гра"
                elif idx <= 4:
                    key = "3–4 гра"
                else:
                    key = "5+ гра"

                buckets[key]["games"] += 1
                if m["won"]:
                    buckets[key]["wins"] += 1
                m_acs = acs_by_match.get(m["match_id"], [])
                if m_acs:
                    buckets[key]["acs_values"].append(sum(m_acs) / len(m_acs))

        formatted_buckets: dict[str, dict[str, Any]] = {}
        for label, data in buckets.items():
            games = data["games"]
            wins = data["wins"]
            losses = games - wins
            wr = (wins / games * 100.0) if games > 0 else 0.0
            avg_acs = (
                sum(data["acs_values"]) / len(data["acs_values"])
                if data["acs_values"]
                else 0.0
            )
            formatted_buckets[label] = {
                "games": games,
                "wins": wins,
                "losses": losses,
                "winrate": wr,
                "avg_acs": avg_acs,
            }

        return {
            "total_matches": len(matches),
            "total_sessions": len(sessions),
            "buckets": formatted_buckets,
        }

    # ------------------------------------------------------------------
    # Стратегії та дефолти (strats)
    # ------------------------------------------------------------------

    async def add_strat(
        self,
        map_name: str,
        side: str,
        title: str,
        description: str,
    ) -> dict[str, Any]:
        """Додає дефолт або сетап у таблицю strats."""
        payload = {
            "map_name": map_name.strip(),
            "side": side,
            "title": title.strip(),
            "description": description.strip(),
        }
        response = await self.client.table("strats").insert(payload).execute()
        return response.data[0] if response.data else payload

    async def get_strats(self, map_name: str) -> list[dict[str, Any]]:
        """Повертає всі збережені стратегії для заданої карти."""
        response = (
            await self.client.table("strats")
            .select("*")
            .ilike("map_name", map_name.strip())
            .order("created_at", desc=False)
            .execute()
        )
        return list(response.data or [])
