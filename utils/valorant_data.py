"""Довідник карт, агентів, ролей Valorant та логіка пре-матч драфту."""

from __future__ import annotations

import re
from collections import Counter
from typing import Iterable

VALORANT_MAPS: list[str] = [
    "Abyss",
    "Ascent",
    "Bind",
    "Breeze",
    "Corrode",
    "Fracture",
    "Haven",
    "Icebox",
    "Lotus",
    "Pearl",
    "Split",
    "Sunset",
]

# Повна таблиця ролей агентів Valorant
AGENT_ROLES: dict[str, str] = {
    # Duelists
    "Iso": "Duelist",
    "Jett": "Duelist",
    "Neon": "Duelist",
    "Phoenix": "Duelist",
    "Raze": "Duelist",
    "Reyna": "Duelist",
    "Waylay": "Duelist",
    "Yoru": "Duelist",
    # Controllers
    "Astra": "Controller",
    "Brimstone": "Controller",
    "Clove": "Controller",
    "Harbor": "Controller",
    "Omen": "Controller",
    "Viper": "Controller",
    # Initiators
    "Breach": "Initiator",
    "Fade": "Initiator",
    "Gekko": "Initiator",
    "KAY/O": "Initiator",
    "Skye": "Initiator",
    "Sova": "Initiator",
    "Tejo": "Initiator",
    # Sentinels
    "Chamber": "Sentinel",
    "Cypher": "Sentinel",
    "Deadlock": "Sentinel",
    "Killjoy": "Sentinel",
    "Sage": "Sentinel",
    "Vyse": "Sentinel",
}

ROLE_UA_LABELS: dict[str, str] = {
    "Controller": "Controller (Смоки)",
    "Initiator": "Initiator (Ініціатор)",
    "Sentinel": "Sentinel (Сентінел)",
    "Duelist": "Duelist (Дуеліст)",
}

# Рекомендовані мета-агенти по ролях для кожної карти
MAP_META_RECOMMENDATIONS: dict[str, dict[str, list[str]]] = {
    "Ascent": {
        "Controller": ["Omen", "Clove"],
        "Initiator": ["Sova", "KAY/O"],
        "Sentinel": ["Killjoy", "Cypher"],
        "Duelist": ["Jett", "Yoru"],
    },
    "Bind": {
        "Controller": ["Brimstone", "Viper", "Clove"],
        "Initiator": ["Skye", "Gekko", "Fade"],
        "Sentinel": ["Cypher", "Deadlock"],
        "Duelist": ["Raze", "Yoru"],
    },
    "Haven": {
        "Controller": ["Omen", "Astra"],
        "Initiator": ["Sova", "Breach"],
        "Sentinel": ["Cypher", "Killjoy"],
        "Duelist": ["Neon", "Jett", "Iso"],
    },
    "Split": {
        "Controller": ["Omen", "Astra", "Viper"],
        "Initiator": ["Skye", "Fade", "Breach"],
        "Sentinel": ["Cypher", "Vyse"],
        "Duelist": ["Raze", "Jett"],
    },
    "Lotus": {
        "Controller": ["Omen", "Viper", "Clove"],
        "Initiator": ["Fade", "Breach", "Tejo"],
        "Sentinel": ["Killjoy", "Cypher"],
        "Duelist": ["Raze", "Neon"],
    },
    "Sunset": {
        "Controller": ["Omen", "Clove"],
        "Initiator": ["Gekko", "Sova", "Breach"],
        "Sentinel": ["Cypher", "Deadlock"],
        "Duelist": ["Neon", "Raze"],
    },
    "Abyss": {
        "Controller": ["Omen", "Astra"],
        "Initiator": ["Sova", "KAY/O", "Tejo"],
        "Sentinel": ["Cypher", "Vyse"],
        "Duelist": ["Jett", "Yoru"],
    },
    "Pearl": {
        "Controller": ["Astra", "Viper"],
        "Initiator": ["Fade", "Sova", "Tejo"],
        "Sentinel": ["Killjoy", "Vyse"],
        "Duelist": ["Jett", "Neon"],
    },
    "Icebox": {
        "Controller": ["Viper", "Harbor"],
        "Initiator": ["Sova", "Gekko"],
        "Sentinel": ["Killjoy", "Sage"],
        "Duelist": ["Jett", "Reyna"],
    },
    "Breeze": {
        "Controller": ["Viper", "Omen"],
        "Initiator": ["Sova", "KAY/O"],
        "Sentinel": ["Cypher", "Chamber"],
        "Duelist": ["Jett", "Yoru"],
    },
    "Fracture": {
        "Controller": ["Brimstone", "Viper"],
        "Initiator": ["Breach", "Tejo", "Fade"],
        "Sentinel": ["Cypher", "Killjoy"],
        "Duelist": ["Neon", "Raze"],
    },
    "Corrode": {
        "Controller": ["Omen", "Viper"],
        "Initiator": ["Fade", "Sova"],
        "Sentinel": ["Cypher", "Vyse"],
        "Duelist": ["Neon", "Raze"],
    },
}

_ROLE_ALIASES: dict[str, str] = {
    "duelist": "Duelist",
    "duelists": "Duelist",
    "дуеліст": "Duelist",
    "дуелісти": "Duelist",
    "дуеліста": "Duelist",
    "дуелістів": "Duelist",
    "controller": "Controller",
    "controllers": "Controller",
    "smoke": "Controller",
    "smokes": "Controller",
    "смок": "Controller",
    "смоки": "Controller",
    "смокер": "Controller",
    "контролер": "Controller",
    "контролери": "Controller",
    "initiator": "Initiator",
    "initiators": "Initiator",
    "init": "Initiator",
    "ініціатор": "Initiator",
    "ініціатори": "Initiator",
    "ініціатора": "Initiator",
    "sentinel": "Sentinel",
    "sentinels": "Sentinel",
    "sent": "Sentinel",
    "сентінел": "Sentinel",
    "сентінели": "Sentinel",
    "сентінела": "Sentinel",
    "страж": "Sentinel",
}


def parse_random_roles(raw_input: str) -> Counter[str]:
    """
    Парсить рядок із піками 2 рандомів, наприклад:
    '2 Duelists', 'Duelist + Controller', 'Jett, Reyna', '1 смок 1 дуеліст'.
    Повертає Counter ролей (максимум 2, але підтримує й довільну кількість).
    """
    text = raw_input.strip().lower()
    counts: Counter[str] = Counter()

    # 1. Шукаємо шаблони з числом перед роллю: "2 duelists", "2 дуелісти"
    pattern = re.compile(r"(\d+)\s*([a-zа-яіїєґ/]+)")
    consumed_spans: list[tuple[int, int]] = []
    for match in pattern.finditer(text):
        num = int(match.group(1))
        token = match.group(2)
        role = _ROLE_ALIASES.get(token)
        if role:
            counts[role] += min(num, 4)
            consumed_spans.append(match.span())

    # Прибираємо вже розпарсені фрагменти
    remaining_chars = list(text)
    for start, end in consumed_spans:
        for i in range(start, end):
            remaining_chars[i] = " "
    remaining = "".join(remaining_chars)

    # 2. Розбиваємо залишок на токени: окремі ролі або імена агентів
    agent_lookup = {name.lower(): role for name, role in AGENT_ROLES.items()}
    tokens = re.findall(r"[a-zа-яіїєґ/]+", remaining)
    for token in tokens:
        if token in _ROLE_ALIASES:
            counts[_ROLE_ALIASES[token]] += 1
        elif token in agent_lookup:
            counts[agent_lookup[token]] += 1

    return counts


def compute_needed_roles(random_roles: Counter[str]) -> list[str]:
    """
    Розраховує оптимальну трійку ролей для нашого тріо,
    щоб 5-ка була збалансованою (мінімум по 1 Controller, Initiator, Sentinel, Duelist + 1 flex).
    """
    core_priority = ["Controller", "Initiator", "Sentinel", "Duelist"]
    needed: list[str] = []

    # Спочатку закриваємо відсутні базові ролі
    for role in core_priority:
        if random_roles.get(role, 0) == 0 and len(needed) < 3:
            needed.append(role)

    # Якщо лишились слоти (менше 3), добираємо flex-ролі за пріоритетом для командної гри
    flex_priority = ["Initiator", "Controller", "Sentinel", "Duelist"]
    total_roles = Counter(random_roles)
    for r in needed:
        total_roles[r] += 1

    for role in flex_priority:
        if len(needed) < 3 and total_roles[role] < 2:
            needed.append(role)
            total_roles[role] += 1

    while len(needed) < 3:
        needed.append("Initiator")

    return needed[:3]


def comp_to_roles(trio_comp: str) -> Counter[str]:
    """Перетворює рядок 'Jett, Omen, Sova' у Counter ролей."""
    agents = [a.strip() for a in trio_comp.split(",") if a.strip()]
    roles: Counter[str] = Counter()
    for agent in agents:
        role = AGENT_ROLES.get(agent)
        if role:
            roles[role] += 1
    return roles


def score_comp_for_needed_roles(
    trio_comp: str,
    needed_roles: Iterable[str],
    random_roles: Counter[str],
) -> tuple[int, int]:
    """
    Оцінює, наскільки історична зв'язка тріо підходить під піки рандомів.
    Повертає (matched_roles_count, overload_penalty).
    """
    needed_counter = Counter(needed_roles)
    comp_roles = comp_to_roles(trio_comp)

    matched = sum((comp_roles & needed_counter).values())
    combined = comp_roles + random_roles
    # Штраф за 3+ агентів однієї ролі в команді (наприклад, 3 дуелісти)
    overload_penalty = sum(max(0, count - 2) for count in combined.values())
    return matched, overload_penalty


def recommend_roles_and_agents(
    map_name: str,
    random_roles: Counter[str],
) -> tuple[list[str], list[str]]:
    """Повертає (потрібні_ролі, рекомендовані_агенти) для заданої карти та піків рандомів."""
    needed_roles = compute_needed_roles(random_roles)
    canonical_map = next(
        (m for m in MAP_META_RECOMMENDATIONS if m.lower() == map_name.strip().lower()),
        None,
    )
    meta = MAP_META_RECOMMENDATIONS.get(
        canonical_map or "",
        {
            "Controller": ["Omen", "Clove"],
            "Initiator": ["Sova", "Fade"],
            "Sentinel": ["Cypher", "Killjoy"],
            "Duelist": ["Jett", "Raze"],
        },
    )

    chosen_agents: list[str] = []
    used: set[str] = set()
    for role in needed_roles:
        candidates = meta.get(role, ["Omen"])
        pick = next((a for a in candidates if a not in used), candidates[0])
        chosen_agents.append(pick)
        used.add(pick)

    return needed_roles, chosen_agents
