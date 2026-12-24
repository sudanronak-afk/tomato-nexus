"""Budget reservation and settlement as single-round-trip functions.

The team's month row is the lock. Running the whole step inside the database keeps that lock for well under a
millisecond, instead of for several network round trips from a busy gateway process.
"""
from alembic import op

revision, down_revision, branch_labels, depends_on = "0002", "0001", None, None

RESERVE = """
CREATE FUNCTION nexus_reserve(p_id uuid, p_request text, p_team uuid, p_month date, p_day date, p_amount numeric, p_tokens bigint, p_ttl int) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE t record; m record; d record;
BEGIN
  SELECT monthly_budget_inr, daily_budget_inr, monthly_token_limit INTO t FROM teams WHERE id = p_team;
  IF NOT FOUND THEN RETURN 'month'; END IF;
  SELECT spent_inr + reserved_inr AS inr, tokens_spent + tokens_reserved AS tok INTO m FROM budget_periods WHERE team_id = p_team AND kind = 'month' AND start = p_month FOR UPDATE;
  IF NOT FOUND THEN
    INSERT INTO budget_periods (team_id, kind, start) VALUES (p_team, 'month', p_month) ON CONFLICT DO NOTHING;
    SELECT spent_inr + reserved_inr AS inr, tokens_spent + tokens_reserved AS tok INTO m FROM budget_periods WHERE team_id = p_team AND kind = 'month' AND start = p_month FOR UPDATE;
  END IF;
  IF m.inr + p_amount > t.monthly_budget_inr THEN RETURN 'month'; END IF;
  IF t.monthly_token_limit IS NOT NULL AND m.tok + p_tokens > t.monthly_token_limit THEN RETURN 'tokens'; END IF;
  SELECT spent_inr + reserved_inr AS inr INTO d FROM budget_periods WHERE team_id = p_team AND kind = 'day' AND start = p_day FOR UPDATE;
  IF NOT FOUND THEN
    INSERT INTO budget_periods (team_id, kind, start) VALUES (p_team, 'day', p_day) ON CONFLICT DO NOTHING;
    SELECT spent_inr + reserved_inr AS inr INTO d FROM budget_periods WHERE team_id = p_team AND kind = 'day' AND start = p_day FOR UPDATE;
  END IF;
  IF t.daily_budget_inr IS NOT NULL AND d.inr + p_amount > t.daily_budget_inr THEN RETURN 'day'; END IF;
  UPDATE budget_periods SET reserved_inr = reserved_inr + p_amount, tokens_reserved = tokens_reserved + p_tokens
    WHERE team_id = p_team AND ((kind = 'month' AND start = p_month) OR (kind = 'day' AND start = p_day));
  INSERT INTO reservations (id, request_id, team_id, month, day, amount_inr, tokens, expires_at)
    VALUES (p_id, p_request, p_team, p_month, p_day, p_amount, p_tokens, now() + make_interval(secs => p_ttl));
  RETURN 'ok';
END $$"""

SETTLE = """
CREATE FUNCTION nexus_settle(p_id uuid, p_team uuid, p_month date, p_day date, p_amount numeric, p_tokens bigint, l jsonb) RETURNS boolean
LANGUAGE plpgsql AS $$
DECLARE v_cost numeric := 0; v_used bigint := 0; v_amount numeric := p_amount; v_tokens bigint := p_tokens;
BEGIN
  IF l IS NOT NULL THEN
    INSERT INTO ledger (request_id, seq, team_id, api_key_id, kind, traffic, provider, model, price_id, usd_inr, input_tokens, output_tokens, usage_source, cost_inr, cache_saved_inr, routing_saved_inr, simulated)
    VALUES (l->>'request_id', (l->>'seq')::int, (l->>'team_id')::uuid, (l->>'api_key_id')::uuid, l->>'kind', l->>'traffic', l->>'provider', l->>'model', (l->>'price_id')::int, (l->>'usd_inr')::numeric,
            (l->>'input_tokens')::int, (l->>'output_tokens')::int, l->>'usage_source', (l->>'cost_inr')::numeric, (l->>'cache_saved_inr')::numeric, (l->>'routing_saved_inr')::numeric, (l->>'simulated')::boolean)
    ON CONFLICT (request_id, seq) DO NOTHING;
    IF NOT FOUND THEN RETURN false; END IF;  -- already settled; never charge twice
    v_cost := (l->>'cost_inr')::numeric; v_used := (l->>'input_tokens')::bigint + (l->>'output_tokens')::bigint;
  END IF;
  UPDATE reservations SET status = CASE WHEN l IS NULL THEN 'released' ELSE 'settled' END WHERE id = p_id AND status = 'held';
  -- If the sweeper already released an expired hold, only the spend is added.
  IF NOT FOUND THEN v_amount := 0; v_tokens := 0; END IF;
  -- Month before day: the same lock order as nexus_reserve, so concurrent requests cannot deadlock.
  UPDATE budget_periods SET reserved_inr = greatest(reserved_inr - v_amount, 0), tokens_reserved = greatest(tokens_reserved - v_tokens, 0), spent_inr = spent_inr + v_cost, tokens_spent = tokens_spent + v_used
    WHERE team_id = p_team AND kind = 'month' AND start = p_month;
  UPDATE budget_periods SET reserved_inr = greatest(reserved_inr - v_amount, 0), tokens_reserved = greatest(tokens_reserved - v_tokens, 0), spent_inr = spent_inr + v_cost, tokens_spent = tokens_spent + v_used
    WHERE team_id = p_team AND kind = 'day' AND start = p_day;
  RETURN true;
END $$"""


def upgrade() -> None:
    op.execute(RESERVE)
    op.execute(SETTLE)
    op.create_index("ix_cache_guard", "cache_entries", ["team_id", "scope_hash", "guard"])


def downgrade() -> None:
    op.drop_index("ix_cache_guard", "cache_entries")
    op.execute("DROP FUNCTION nexus_settle(uuid, uuid, date, date, numeric, bigint, jsonb)")
    op.execute("DROP FUNCTION nexus_reserve(uuid, text, uuid, date, date, numeric, bigint, int)")
