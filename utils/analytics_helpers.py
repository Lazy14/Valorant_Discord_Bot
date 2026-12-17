"""Допоміжні функції для сесій, Elo Protection (детектора втоми) та форматування."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

SESSION_GAP_SECONDS = 60 * 60  # 60 хвилин між матчами однієї сесії
AVG_ROUND_DURATION_SECONDS = 100  # ~1 хв 40 с на раунд у середньому (для оцінки завершення матчу)
FATIGUE_MIN_LOSS_STREAK = 2
FATIGUE_ACS_DROP_THRESHOLD = 0.15  # Падіння середнього ACS > 15%
FATIGUE_MIN_BASELINE_MATCHES = 3


@dataclass(frozen=True)
class FatigueAlert:
    """Результат перевірки Elo Protection для поточної сесії."""

    triggered: bool
    consecutive_losses: int
    session_avg_acs: float
    baseline_avg_acs: float
    acs_drop_percent: float


def compute_session_id(
    match_started_at: datetime,
    previous_match: Optional[dict[str, Any]],
) -> str:
    """
    Визначає session_id для нового матчу.
    Якщо інтервал між попереднім матчем (з урахуванням його тривалості) та початком
    нового становить менше 60 хвилин — матчі об'єднуються в одну сесію.
    """
    if match_started_at.tzinfo is None:
        match_started_at = match_started_at.replace(tzinfo=timezone.utc)

    if previous_match is None:
        return f"sess_{match_started_at.strftime('%Y%m%d_%H%M')}"

    raw_prev_start = previous_match["started_at"]
    if isinstance(raw_prev_start, datetime):
        prev_start = raw_prev_start if raw_prev_start.tzinfo else raw_prev_start.replace(tzinfo=timezone.utc)
    else:
        prev_start = datetime.fromisoformat(str(raw_prev_start).replace("Z", "+00:00"))
        if prev_start.tzinfo is None:
            prev_start = prev_start.replace(tzinfo=timezone.utc)

    # Оцінюємо час завершення попереднього матчу через зіграні раунди
    prev_rounds = int(previous_match.get("rounds_won", 0)) + int(previous_match.get("rounds_lost", 0))
    estimated_duration_sec = max(0, min(prev_rounds * AVG_ROUND_DURATION_SECONDS, 75 * 60))
    estimated_prev_end = prev_start + timedelta(seconds=estimated_duration_sec)

    gap_from_end = (match_started_at - estimated_prev_end).total_seconds()
    gap_from_start = (match_started_at - prev_start).total_seconds()

    # Якщо матч зіграно в межах 60 хвилин після попереднього — продовжуємо поточну сесію
    if gap_from_end < SESSION_GAP_SECONDS and gap_from_start >= -SESSION_GAP_SECONDS:
        return str(previous_match["session_id"])

    return f"sess_{match_started_at.strftime('%Y%m%d_%H%M')}"


def evaluate_fatigue_alert(
    consecutive_losses: int,
    session_avg_acs: float,
    baseline_avg_acs: float,
    baseline_matches_count: int,
) -> FatigueAlert:
    """
    Перевіряє умову Elo Protection:
    - 2+ поразки поспіль у поточній сесії;
    - середній ACS тріо впав більш ніж на 15% порівняно з базовим середнім.
    """
    if baseline_matches_count < FATIGUE_MIN_BASELINE_MATCHES or baseline_avg_acs <= 0:
        return FatigueAlert(
            triggered=False,
            consecutive_losses=consecutive_losses,
            session_avg_acs=session_avg_acs,
            baseline_avg_acs=baseline_avg_acs,
            acs_drop_percent=0.0,
        )

    drop_ratio = (baseline_avg_acs - session_avg_acs) / baseline_avg_acs
    drop_percent = drop_ratio * 100.0
    triggered = (
        consecutive_losses >= FATIGUE_MIN_LOSS_STREAK
        and drop_ratio > FATIGUE_ACS_DROP_THRESHOLD
    )

    return FatigueAlert(
        triggered=triggered,
        consecutive_losses=consecutive_losses,
        session_avg_acs=session_avg_acs,
        baseline_avg_acs=baseline_avg_acs,
        acs_drop_percent=drop_percent,
    )


def format_rr(value: int | float) -> str:
    """Форматує зміну RR зі знаком (+21 / -15 / 0)."""
    rounded = int(round(value))
    if rounded > 0:
        return f"+{rounded}"
    return str(rounded)


def build_progress_bar(percent: float, length: int = 10) -> str:
    """Створює текстовий прогрес-бар для Embed."""
    clamped = max(0.0, min(100.0, percent))
    filled = int(round((clamped / 100.0) * length))
    return "🟩" * filled + "⬜" * (length - filled)
