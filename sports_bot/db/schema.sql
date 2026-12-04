-- Justapedia Universal Sports Statistics Bot — PostgreSQL Schema

CREATE TABLE IF NOT EXISTS sports (
    id SERIAL PRIMARY KEY,
    slug VARCHAR(64) UNIQUE NOT NULL,
    name VARCHAR(128) NOT NULL,
    infobox_templates JSONB NOT NULL DEFAULT '[]'::jsonb,
    discovery_categories JSONB NOT NULL DEFAULT '[]'::jsonb,
    stat_fields JSONB NOT NULL DEFAULT '[]'::jsonb,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS teams (
    id SERIAL PRIMARY KEY,
    sport_id INTEGER REFERENCES sports(id) ON DELETE SET NULL,
    name VARCHAR(255) NOT NULL,
    normalized_name VARCHAR(255) NOT NULL,
    country VARCHAR(128),
    external_ids JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (sport_id, normalized_name)
);

CREATE TABLE IF NOT EXISTS competitions (
    id SERIAL PRIMARY KEY,
    sport_id INTEGER REFERENCES sports(id) ON DELETE SET NULL,
    name VARCHAR(255) NOT NULL,
    normalized_name VARCHAR(255) NOT NULL,
    country_or_region VARCHAR(128),
    level VARCHAR(64),
    external_ids JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (sport_id, normalized_name)
);

CREATE TABLE IF NOT EXISTS seasons (
    id SERIAL PRIMARY KEY,
    label VARCHAR(64) UNIQUE NOT NULL,
    start_year INTEGER,
    end_year INTEGER,
    is_current BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS players (
    id SERIAL PRIMARY KEY,
    justapedia_page_id BIGINT UNIQUE,
    justapedia_title VARCHAR(512) UNIQUE NOT NULL,
    normalized_name VARCHAR(512) NOT NULL,
    full_name VARCHAR(512) NOT NULL,
    sport_id INTEGER REFERENCES sports(id) ON DELETE SET NULL,
    sport_slug VARCHAR(64) NOT NULL,
    infobox_template VARCHAR(255),
    wikidata_qid VARCHAR(64),
    nationality VARCHAR(128),
    birth_date DATE,
    current_team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL,
    current_team_name VARCHAR(255),
    career_teams JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    monitored BOOLEAN NOT NULL DEFAULT TRUE,
    match_confidence DOUBLE PRECISION DEFAULT 0.0,
    match_status VARCHAR(32) NOT NULL DEFAULT 'unmatched', -- unmatched, matched, needs_review, rejected
    last_revid BIGINT,
    last_sync_at TIMESTAMPTZ,
    last_edit_at TIMESTAMPTZ,
    discovered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_players_sport_slug ON players(sport_slug);
CREATE INDEX IF NOT EXISTS idx_players_normalized_name ON players(normalized_name);
CREATE INDEX IF NOT EXISTS idx_players_match_status ON players(match_status);
CREATE INDEX IF NOT EXISTS idx_players_monitored_active ON players(monitored, is_active);
CREATE INDEX IF NOT EXISTS idx_players_wikidata_qid ON players(wikidata_qid);

CREATE TABLE IF NOT EXISTS data_sources (
    id SERIAL PRIMARY KEY,
    slug VARCHAR(64) UNIQUE NOT NULL,
    name VARCHAR(128) NOT NULL,
    base_url VARCHAR(512) NOT NULL,
    priority INTEGER NOT NULL DEFAULT 10,
    requires_api_key BOOLEAN NOT NULL DEFAULT FALSE,
    is_configured BOOLEAN NOT NULL DEFAULT TRUE,
    rate_limit_rpm INTEGER NOT NULL DEFAULT 30,
    total_requests BIGINT NOT NULL DEFAULT 0,
    failed_requests BIGINT NOT NULL DEFAULT 0,
    last_request_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS player_external_ids (
    id SERIAL PRIMARY KEY,
    player_id INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    source_slug VARCHAR(64) NOT NULL,
    external_id VARCHAR(255) NOT NULL,
    external_url VARCHAR(1024),
    confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    verified BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (player_id, source_slug),
    UNIQUE (source_slug, external_id)
);

CREATE INDEX IF NOT EXISTS idx_player_ext_ids_player ON player_external_ids(player_id);

CREATE TABLE IF NOT EXISTS player_statistics (
    id SERIAL PRIMARY KEY,
    player_id INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    sport_slug VARCHAR(64) NOT NULL,
    scope VARCHAR(32) NOT NULL DEFAULT 'career', -- career, season, competition
    season_label VARCHAR(64) NOT NULL DEFAULT 'career',
    competition_name VARCHAR(255) NOT NULL DEFAULT 'all',
    team_name VARCHAR(255) NOT NULL DEFAULT '',
    previous_stats JSONB NOT NULL DEFAULT '{}'::jsonb,
    current_stats JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_provider VARCHAR(128) NOT NULL,
    source_url VARCHAR(1024),
    retrieved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (player_id, scope, season_label, competition_name, team_name)
);

CREATE INDEX IF NOT EXISTS idx_player_stats_player ON player_statistics(player_id);
CREATE INDEX IF NOT EXISTS idx_player_stats_sport ON player_statistics(sport_slug);

CREATE TABLE IF NOT EXISTS sync_jobs (
    id SERIAL PRIMARY KEY,
    player_id INTEGER REFERENCES players(id) ON DELETE CASCADE,
    justapedia_title VARCHAR(512) NOT NULL,
    sport_slug VARCHAR(64) NOT NULL,
    job_type VARCHAR(64) NOT NULL DEFAULT 'sync_stats', -- discover, match, sync_stats, publish_edit
    status VARCHAR(32) NOT NULL DEFAULT 'pending', -- pending, running, completed, failed, needs_review, cancelled
    priority INTEGER NOT NULL DEFAULT 5,
    proposed_diff TEXT,
    proposed_summary VARCHAR(512),
    proposed_stats JSONB,
    source_provider VARCHAR(128),
    source_url VARCHAR(1024),
    match_candidates JSONB,
    error_message TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    scheduled_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_sync_jobs_status_prio ON sync_jobs(status, priority DESC, scheduled_at ASC);
CREATE INDEX IF NOT EXISTS idx_sync_jobs_player ON sync_jobs(player_id);

CREATE TABLE IF NOT EXISTS edit_history (
    id SERIAL PRIMARY KEY,
    player_id INTEGER REFERENCES players(id) ON DELETE SET NULL,
    justapedia_title VARCHAR(512) NOT NULL,
    justapedia_page_id BIGINT,
    sport_slug VARCHAR(64) NOT NULL,
    old_revid BIGINT,
    new_revid BIGINT,
    diff_url VARCHAR(1024),
    edit_summary VARCHAR(512) NOT NULL,
    changed_fields JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_provider VARCHAR(128) NOT NULL,
    source_url VARCHAR(1024),
    dry_run BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(32) NOT NULL DEFAULT 'published', -- published, dry_run, reverted, skipped_noop
    operator_username VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_edit_history_created ON edit_history(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_edit_history_sport ON edit_history(sport_slug);

CREATE TABLE IF NOT EXISTS failed_jobs (
    id SERIAL PRIMARY KEY,
    sync_job_id INTEGER REFERENCES sync_jobs(id) ON DELETE SET NULL,
    player_id INTEGER REFERENCES players(id) ON DELETE SET NULL,
    justapedia_title VARCHAR(512),
    sport_slug VARCHAR(64),
    stage VARCHAR(64) NOT NULL,
    error_type VARCHAR(128) NOT NULL,
    error_message TEXT NOT NULL,
    payload JSONB,
    retry_count INTEGER NOT NULL DEFAULT 0,
    resolved BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_failed_jobs_resolved ON failed_jobs(resolved, created_at DESC);

CREATE TABLE IF NOT EXISTS bot_settings (
    id INTEGER PRIMARY KEY DEFAULT 1,
    is_running BOOLEAN NOT NULL DEFAULT FALSE,
    emergency_stop BOOLEAN NOT NULL DEFAULT FALSE,
    dry_run BOOLEAN NOT NULL DEFAULT TRUE,
    poll_interval_seconds INTEGER NOT NULL DEFAULT 15,
    discovery_interval_seconds INTEGER NOT NULL DEFAULT 300,
    max_concurrent_workers INTEGER NOT NULL DEFAULT 4,
    active_workers INTEGER NOT NULL DEFAULT 0,
    last_successful_sync_at TIMESTAMPTZ,
    last_discovery_at TIMESTAMPTZ,
    last_heartbeat_at TIMESTAMPTZ,
    operator_username VARCHAR(255),
    total_api_requests BIGINT NOT NULL DEFAULT 0,
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT single_row CHECK (id = 1)
);

CREATE TABLE IF NOT EXISTS bot_activity_logs (
    id SERIAL PRIMARY KEY,
    level VARCHAR(16) NOT NULL DEFAULT 'info', -- info, success, warn, error
    stage VARCHAR(64) NOT NULL DEFAULT 'worker',
    sport_slug VARCHAR(64),
    player_title VARCHAR(512),
    message TEXT NOT NULL,
    metadata JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_bot_activity_logs_created ON bot_activity_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_bot_activity_logs_level ON bot_activity_logs(level);

-- Seed default bot settings row
INSERT INTO bot_settings (id, is_running, emergency_stop, dry_run)
VALUES (1, FALSE, FALSE, TRUE)
ON CONFLICT (id) DO NOTHING;

-- Seed supported sports
INSERT INTO sports (slug, name, infobox_templates, discovery_categories, stat_fields) VALUES
('football', 'Football / Soccer',
 '["Infobox football biography"]'::jsonb,
 '["Category:Association football players", "Category:Living people"]'::jsonb,
 '["appearances", "goals", "assists", "yellow_cards", "red_cards", "clean_sheets", "matches_played", "international_appearances", "international_goals"]'::jsonb),
('cricket', 'Cricket',
 '["Infobox cricketer"]'::jsonb,
 '["Category:Cricketers"]'::jsonb,
 '["matches", "innings", "runs", "batting_average", "strike_rate", "centuries", "half_centuries", "wickets", "bowling_average", "economy_rate"]'::jsonb),
('basketball', 'Basketball',
 '["Infobox basketball biography"]'::jsonb,
 '["Category:Basketball players", "Category:NBA players"]'::jsonb,
 '["games_played", "points", "rebounds", "assists", "steals", "blocks", "field_goal_pct"]'::jsonb),
('baseball', 'Baseball',
 '["Infobox baseball biography"]'::jsonb,
 '["Category:Baseball players", "Category:Major League Baseball players"]'::jsonb,
 '["games", "home_runs", "batting_average", "rbis", "hits", "strikeouts", "era"]'::jsonb),
('american-football', 'American Football',
 '["Infobox NFL biography", "Infobox college football player"]'::jsonb,
 '["Category:American football players", "Category:National Football League players"]'::jsonb,
 '["games_played", "passing_yards", "passing_tds", "interceptions", "rushing_yards", "rushing_tds", "receptions", "receiving_yards", "tackles", "sacks"]'::jsonb),
('tennis', 'Tennis',
 '["Infobox tennis biography"]'::jsonb,
 '["Category:Tennis players"]'::jsonb,
 '["matches_played", "wins", "losses", "titles", "ranking", "win_percentage"]'::jsonb),
('rugby', 'Rugby',
 '["Infobox rugby biography", "Infobox rugby league biography"]'::jsonb,
 '["Category:Rugby union players", "Category:Rugby league players"]'::jsonb,
 '["appearances", "points", "tries", "conversions", "penalties", "international_caps", "international_points"]'::jsonb),
('ice-hockey', 'Ice Hockey',
 '["Infobox ice hockey player"]'::jsonb,
 '["Category:Ice hockey players", "Category:NHL players"]'::jsonb,
 '["games_played", "goals", "assists", "points", "penalty_minutes", "plus_minus"]'::jsonb),
('volleyball', 'Volleyball',
 '["Infobox volleyball biography", "Infobox volleyball player"]'::jsonb,
 '["Category:Volleyball players"]'::jsonb,
 '["matches_played", "points", "spikes", "blocks", "aces"]'::jsonb)
ON CONFLICT (slug) DO NOTHING;

-- Seed external data sources
INSERT INTO data_sources (slug, name, base_url, priority, requires_api_key, is_configured, rate_limit_rpm) VALUES
('espn', 'ESPN Public Sports API', 'https://site.api.espn.com', 1, FALSE, TRUE, 40),
('mlb_stats', 'MLB Official Stats API', 'https://statsapi.mlb.com/api/v1', 1, FALSE, TRUE, 60),
('nhl_api', 'NHL Official API', 'https://api-web.nhle.com/v1', 1, FALSE, TRUE, 60),
('wikidata', 'Wikidata Entity & ID API', 'https://www.wikidata.org/w/api.php', 2, FALSE, TRUE, 45),
('api_football', 'API-Football (v3)', 'https://v3.football.api-sports.io', 1, TRUE, FALSE, 10),
('cricapi', 'CricAPI / CricketData', 'https://api.cricapi.com/v1', 1, TRUE, FALSE, 15),
('thesportsdb', 'TheSportsDB', 'https://www.thesportsdb.com/api/v1/json', 3, TRUE, FALSE, 20)
ON CONFLICT (slug) DO NOTHING;
