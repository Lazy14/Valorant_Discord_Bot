-- ==============================================================================
-- Valorant Trio Ranked Analytics Bot — Supabase (PostgreSQL) Schema
-- Виконайте цей скрипт у Supabase Dashboard -> SQL Editor -> New Query -> Run
-- ==============================================================================

-- 1. Таблиця зареєстрованих гравців тріо
CREATE TABLE IF NOT EXISTS public.players (
    discord_id BIGINT PRIMARY KEY,
    riot_name TEXT NOT NULL,
    riot_tag TEXT NOT NULL,
    puuid TEXT UNIQUE NOT NULL,
    region TEXT NOT NULL DEFAULT 'eu',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Таблиця рейтингових матчів, зіграних саме тріо в одній команді
CREATE TABLE IF NOT EXISTS public.matches (
    match_id TEXT PRIMARY KEY,
    map_name TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    won BOOLEAN NOT NULL,
    rounds_won INT NOT NULL DEFAULT 0,
    rounds_lost INT NOT NULL DEFAULT 0,
    attack_won INT NOT NULL DEFAULT 0,
    attack_lost INT NOT NULL DEFAULT 0,
    defense_won INT NOT NULL DEFAULT 0,
    defense_lost INT NOT NULL DEFAULT 0,
    pistol_won INT NOT NULL DEFAULT 0,
    trio_comp TEXT NOT NULL,
    session_id TEXT NOT NULL
);

-- 3. Індивідуальна статистика кожного гравця тріо в межах матчу
CREATE TABLE IF NOT EXISTS public.player_match_stats (
    id BIGSERIAL PRIMARY KEY,
    match_id TEXT NOT NULL REFERENCES public.matches(match_id) ON DELETE CASCADE,
    puuid TEXT NOT NULL REFERENCES public.players(puuid) ON DELETE CASCADE,
    agent TEXT NOT NULL,
    acs INT NOT NULL DEFAULT 0,
    kills INT NOT NULL DEFAULT 0,
    deaths INT NOT NULL DEFAULT 0,
    assists INT NOT NULL DEFAULT 0,
    hs_percent REAL NOT NULL DEFAULT 0.0,
    first_bloods INT NOT NULL DEFAULT 0,
    first_deaths INT NOT NULL DEFAULT 0,
    rr_change INT NOT NULL DEFAULT 0,
    CONSTRAINT uq_player_match UNIQUE (match_id, puuid)
);

-- 4. База дефолтних стратегій і сетапів по картах
CREATE TABLE IF NOT EXISTS public.strats (
    id BIGSERIAL PRIMARY KEY,
    map_name TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('Attack', 'Defense')),
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ==============================================================================
-- Індекси для швидкої аналітики та зовнішніх ключів
-- (match_id у player_match_stats вже індексується через uq_player_match)
-- ==============================================================================
CREATE INDEX IF NOT EXISTS idx_matches_started_at ON public.matches (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_matches_map_name ON public.matches (map_name);
CREATE INDEX IF NOT EXISTS idx_matches_session_id ON public.matches (session_id);
CREATE INDEX IF NOT EXISTS idx_player_stats_puuid ON public.player_match_stats (puuid);
CREATE INDEX IF NOT EXISTS idx_strats_map_side ON public.strats (map_name, side);

-- ==============================================================================
-- Безпека: Row Level Security (RLS)
-- Вмикаємо RLS без публічних політик: anon/authenticated не мають доступу,
-- а серверний бот із секретним ключем (sb_secret_ / service_role) працює повністю.
-- ==============================================================================
ALTER TABLE public.players ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.matches ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.player_match_stats ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.strats ENABLE ROW LEVEL SECURITY;
