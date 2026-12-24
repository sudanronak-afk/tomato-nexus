"""initial schema"""
import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS vector')
    op.create_table('agent_sessions',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('customer_id', sa.String(length=20), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('audit_log',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('actor', sa.String(length=160), nullable=False),
    sa.Column('action', sa.String(length=80), nullable=False),
    sa.Column('target_type', sa.String(length=40), nullable=False),
    sa.Column('target_id', sa.String(length=160), nullable=False),
    sa.Column('detail', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_audit_log_action'), 'audit_log', ['action'], unique=False)
    op.create_table('datasets',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('dead_letters',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('stream_id', sa.String(length=40), nullable=False),
    sa.Column('reason', sa.String(length=300), nullable=False),
    sa.Column('payload', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('stream_id')
    )
    op.create_table('fx_rates',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('usd_inr', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('source', sa.Text(), nullable=False),
    sa.Column('effective_from', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('health_events',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('model_id', sa.String(length=120), nullable=False),
    sa.Column('from_state', sa.String(length=12), nullable=False),
    sa.Column('to_state', sa.String(length=12), nullable=False),
    sa.Column('reason', sa.String(length=200), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_health_model_time', 'health_events', ['model_id', 'created_at'], unique=False)
    op.create_table('orders',
    sa.Column('id', sa.String(length=20), nullable=False),
    sa.Column('customer_id', sa.String(length=20), nullable=False),
    sa.Column('product', sa.String(length=120), nullable=False),
    sa.Column('category', sa.String(length=40), nullable=False),
    sa.Column('unit_price_inr', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('returned_quantity', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('condition', sa.String(length=30), nullable=False),
    sa.Column('disputed', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('ordered_days_ago', sa.Integer(), nullable=False),
    sa.Column('delivered_days_ago', sa.Integer(), nullable=True),
    sa.Column('scenario', sa.String(length=120), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_orders_customer_id'), 'orders', ['customer_id'], unique=False)
    op.create_table('prompts',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('restricted', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('provider_models',
    sa.Column('id', sa.String(length=120), nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=False),
    sa.Column('model', sa.String(length=120), nullable=False),
    sa.Column('display_name', sa.String(length=120), nullable=False),
    sa.Column('credential_ref', sa.String(length=60), nullable=False),
    sa.Column('enabled', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('capabilities', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('context_window', sa.Integer(), nullable=False),
    sa.Column('max_output_tokens', sa.Integer(), nullable=False),
    sa.Column('quality_prior', sa.Float(), nullable=False),
    sa.Column('quality_measured', sa.Double(), nullable=True),
    sa.Column('quality_samples', sa.Integer(), server_default='0', nullable=False),
    sa.Column('latency_prior_ms', sa.Integer(), server_default='1500', nullable=False),
    sa.Column('rpm_limit', sa.Integer(), nullable=True),
    sa.Column('rpd_limit', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_provider_models_provider'), 'provider_models', ['provider'], unique=False)
    op.create_table('refund_policies',
    sa.Column('category', sa.String(length=40), nullable=False),
    sa.Column('window_days', sa.Integer(), nullable=False),
    sa.Column('damaged_window_days', sa.Integer(), nullable=False),
    sa.Column('restocking_fee_pct', sa.Integer(), nullable=False),
    sa.Column('refundable', sa.Boolean(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('category')
    )
    op.create_table('teams',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('slug', sa.String(length=140), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
    sa.Column('origin', sa.String(length=16), server_default='admin', nullable=False),
    sa.Column('rpm_limit', sa.Integer(), server_default='60', nullable=False),
    sa.Column('monthly_token_limit', sa.BigInteger(), nullable=True),
    sa.Column('monthly_budget_inr', sa.Numeric(precision=18, scale=8), server_default='100', nullable=False),
    sa.Column('daily_budget_inr', sa.Numeric(precision=18, scale=8), nullable=True),
    sa.Column('blocked_topics', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('routing_policy', sa.String(length=20), server_default='BALANCED', nullable=False),
    sa.Column('routing_weights', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('cache_enabled', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('cache_ttl_s', sa.Integer(), server_default='3600', nullable=False),
    sa.Column('cache_threshold', sa.Float(), server_default='0.87', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("routing_policy in ('CHEAPEST','FASTEST','BEST_QUALITY','BALANCED')", name='ck_team_policy'),
    sa.CheckConstraint('rpm_limit >= 0 and monthly_budget_inr >= 0', name='ck_team_limits'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('slug')
    )
    op.create_table('agent_messages',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('session_id', sa.UUID(), nullable=False),
    sa.Column('message', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['agent_sessions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_agent_messages_session_id'), 'agent_messages', ['session_id'], unique=False)
    op.create_table('api_keys',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('team_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('key_hash', sa.String(length=64), nullable=False),
    sa.Column('prefix', sa.String(length=24), nullable=False),
    sa.Column('rpm_limit', sa.Integer(), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('key_hash')
    )
    op.create_index(op.f('ix_api_keys_team_id'), 'api_keys', ['team_id'], unique=False)
    op.create_table('budget_periods',
    sa.Column('team_id', sa.UUID(), nullable=False),
    sa.Column('kind', sa.String(length=5), nullable=False),
    sa.Column('start', sa.Date(), nullable=False),
    sa.Column('spent_inr', sa.Numeric(precision=18, scale=8), server_default='0', nullable=False),
    sa.Column('reserved_inr', sa.Numeric(precision=18, scale=8), server_default='0', nullable=False),
    sa.Column('tokens_spent', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('tokens_reserved', sa.BigInteger(), server_default='0', nullable=False),
    sa.CheckConstraint('spent_inr >= 0 and reserved_inr >= 0 and tokens_reserved >= 0', name='ck_budget_nonneg'),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('team_id', 'kind', 'start')
    )
    op.create_table('cache_entries',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('team_id', sa.UUID(), nullable=False),
    sa.Column('scope_hash', sa.String(length=64), nullable=False),
    sa.Column('query_hash', sa.String(length=64), nullable=False),
    sa.Column('guard', sa.String(length=200), server_default='', nullable=False),
    sa.Column('query_preview', sa.String(length=160), nullable=False),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=False),
    sa.Column('response', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=False),
    sa.Column('model', sa.String(length=120), nullable=False),
    sa.Column('input_tokens', sa.Integer(), nullable=False),
    sa.Column('output_tokens', sa.Integer(), nullable=False),
    sa.Column('cost_inr', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('hits', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('team_id', 'scope_hash', 'query_hash')
    )
    op.create_index('ix_cache_expiry', 'cache_entries', ['expires_at'], unique=False)
    op.create_table('dataset_versions',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('dataset_id', sa.UUID(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('items', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['dataset_id'], ['datasets.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('dataset_id', 'version')
    )
    op.create_table('experiments',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('team_id', sa.UUID(), nullable=True),
    sa.Column('control_model', sa.String(length=120), nullable=True),
    sa.Column('candidate_model', sa.String(length=120), nullable=False),
    sa.Column('traffic_pct', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='running', nullable=False),
    sa.Column('created_by', sa.String(length=160), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('stopped_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("kind in ('ab','shadow')", name='ck_exp_kind'),
    sa.CheckConstraint('traffic_pct between 0 and 100', name='ck_exp_pct'),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('ledger',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('request_id', sa.String(length=48), nullable=False),
    sa.Column('seq', sa.Integer(), server_default='0', nullable=False),
    sa.Column('team_id', sa.UUID(), nullable=False),
    sa.Column('api_key_id', sa.UUID(), nullable=True),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('traffic', sa.String(length=12), server_default='live', nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=True),
    sa.Column('model', sa.String(length=120), nullable=True),
    sa.Column('price_id', sa.Integer(), nullable=True),
    sa.Column('usd_inr', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('input_tokens', sa.Integer(), server_default='0', nullable=False),
    sa.Column('output_tokens', sa.Integer(), server_default='0', nullable=False),
    sa.Column('usage_source', sa.String(length=12), nullable=False),
    sa.Column('cost_inr', sa.Numeric(precision=18, scale=8), server_default='0', nullable=False),
    sa.Column('cache_saved_inr', sa.Numeric(precision=18, scale=8), server_default='0', nullable=False),
    sa.Column('routing_saved_inr', sa.Numeric(precision=18, scale=8), server_default='0', nullable=False),
    sa.Column('simulated', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('request_id', 'seq')
    )
    op.create_index('ix_ledger_team_time', 'ledger', ['team_id', 'created_at'], unique=False)
    op.create_index('ix_ledger_time', 'ledger', ['created_at'], unique=False)
    op.create_table('model_prices',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('model_id', sa.String(length=120), nullable=False),
    sa.Column('input_per_m_usd', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('output_per_m_usd', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('effective_from', sa.DateTime(timezone=True), nullable=False),
    sa.Column('effective_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('source', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['model_id'], ['provider_models.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('model_id', 'effective_from')
    )
    op.create_table('prompt_permissions',
    sa.Column('prompt_id', sa.UUID(), nullable=False),
    sa.Column('team_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['prompt_id'], ['prompts.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('prompt_id', 'team_id')
    )
    op.create_table('prompt_versions',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('prompt_id', sa.UUID(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('variables', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='draft', nullable=False),
    sa.Column('created_by', sa.String(length=160), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status in ('draft','candidate','active','archived')", name='ck_prompt_status'),
    sa.ForeignKeyConstraint(['prompt_id'], ['prompts.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('prompt_id', 'version')
    )
    op.create_index('uq_prompt_active', 'prompt_versions', ['prompt_id'], unique=True, postgresql_where=sa.text("status = 'active'"))
    op.create_table('refund_confirmations',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('session_id', sa.UUID(), nullable=False),
    sa.Column('order_id', sa.String(length=20), nullable=False),
    sa.Column('amount_inr', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='pending', nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['agent_sessions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('refunds',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('order_id', sa.String(length=20), nullable=False),
    sa.Column('session_id', sa.UUID(), nullable=True),
    sa.Column('amount_inr', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='initiated', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['agent_sessions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('order_id', 'session_id', postgresql_nulls_not_distinct=True)
    )
    op.create_table('reservations',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('request_id', sa.String(length=48), nullable=False),
    sa.Column('team_id', sa.UUID(), nullable=False),
    sa.Column('month', sa.Date(), nullable=False),
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('amount_inr', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('tokens', sa.BigInteger(), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='held', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_res_held', 'reservations', ['expires_at'], unique=False, postgresql_where=sa.text("status = 'held'"))
    op.create_index(op.f('ix_reservations_request_id'), 'reservations', ['request_id'], unique=False)
    op.create_table('traces',
    sa.Column('request_id', sa.String(length=48), nullable=False),
    sa.Column('parent_id', sa.String(length=80), nullable=True),
    sa.Column('team_id', sa.UUID(), nullable=False),
    sa.Column('api_key_id', sa.UUID(), nullable=True),
    sa.Column('traffic', sa.String(length=12), server_default='live', nullable=False),
    sa.Column('requested_model', sa.String(length=160), nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=True),
    sa.Column('model', sa.String(length=120), nullable=True),
    sa.Column('routing_policy', sa.String(length=20), nullable=True),
    sa.Column('stream', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('status', sa.Integer(), nullable=False),
    sa.Column('error_code', sa.String(length=60), nullable=True),
    sa.Column('input_tokens', sa.Integer(), server_default='0', nullable=False),
    sa.Column('output_tokens', sa.Integer(), server_default='0', nullable=False),
    sa.Column('usage_source', sa.String(length=12), server_default='none', nullable=False),
    sa.Column('cost_inr', sa.Numeric(precision=18, scale=8), server_default='0', nullable=False),
    sa.Column('latency_ms', sa.Double(), nullable=False),
    sa.Column('overhead_ms', sa.Double(), nullable=True),
    sa.Column('ttft_ms', sa.Double(), nullable=True),
    sa.Column('cache', sa.String(length=12), server_default='bypass', nullable=False),
    sa.Column('fallback_used', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('chaos_injected', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('chaos_target', sa.String(length=80), nullable=True),
    sa.Column('pii_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('pii_types', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('guardrail', sa.String(length=24), server_default='passed', nullable=False),
    sa.Column('schema_result', sa.String(length=16), nullable=True),
    sa.Column('prompt_name', sa.String(length=120), nullable=True),
    sa.Column('prompt_version', sa.Integer(), nullable=True),
    sa.Column('experiment_id', sa.UUID(), nullable=True),
    sa.Column('variant', sa.String(length=12), nullable=True),
    sa.Column('simulated', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('spans', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('decision', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('attempts', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('request_id')
    )
    op.create_index(op.f('ix_traces_experiment_id'), 'traces', ['experiment_id'], unique=False)
    op.create_index(op.f('ix_traces_parent_id'), 'traces', ['parent_id'], unique=False)
    op.create_index('ix_traces_team_time', 'traces', ['team_id', 'created_at'], unique=False)
    op.create_index('ix_traces_time', 'traces', ['created_at'], unique=False)
    op.create_table('eval_runs',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('dataset_version_id', sa.UUID(), nullable=False),
    sa.Column('variants', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('config', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('status', sa.String(length=12), server_default='queued', nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_by', sa.String(length=160), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('resume_after', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['dataset_version_id'], ['dataset_versions.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('prompt_activations',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('prompt_id', sa.UUID(), nullable=False),
    sa.Column('version_id', sa.UUID(), nullable=False),
    sa.Column('previous_version_id', sa.UUID(), nullable=True),
    sa.Column('action', sa.String(length=10), nullable=False),
    sa.Column('actor', sa.String(length=160), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['prompt_id'], ['prompts.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['version_id'], ['prompt_versions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_prompt_activations_prompt_id'), 'prompt_activations', ['prompt_id'], unique=False)
    op.create_table('shadow_results',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('experiment_id', sa.UUID(), nullable=False),
    sa.Column('primary_request_id', sa.String(length=48), nullable=False),
    sa.Column('primary_model', sa.String(length=160), nullable=False),
    sa.Column('candidate_model', sa.String(length=160), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('similarity', sa.Double(), nullable=True),
    sa.Column('tool_calls_match', sa.Boolean(), nullable=True),
    sa.Column('primary_latency_ms', sa.Double(), nullable=False),
    sa.Column('candidate_latency_ms', sa.Double(), nullable=True),
    sa.Column('primary_cost_inr', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('candidate_cost_inr', sa.Numeric(precision=18, scale=8), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['experiment_id'], ['experiments.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('primary_request_id')
    )
    op.create_index(op.f('ix_shadow_results_experiment_id'), 'shadow_results', ['experiment_id'], unique=False)
    op.create_table('eval_results',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('variant', sa.Integer(), nullable=False),
    sa.Column('item', sa.Integer(), nullable=False),
    sa.Column('passed', sa.Boolean(), nullable=False),
    sa.Column('checks', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('output', sa.Text(), nullable=False),
    sa.Column('schema_valid', sa.Boolean(), nullable=True),
    sa.Column('safety_violation', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('judge_score', sa.Double(), nullable=True),
    sa.Column('latency_ms', sa.Double(), nullable=False),
    sa.Column('input_tokens', sa.Integer(), nullable=False),
    sa.Column('output_tokens', sa.Integer(), nullable=False),
    sa.Column('cost_inr', sa.Numeric(precision=18, scale=8), nullable=False),
    sa.Column('model', sa.String(length=160), nullable=False),
    sa.Column('request_id', sa.String(length=48), nullable=True),
    sa.Column('simulated', sa.Boolean(), server_default='false', nullable=False),
    sa.ForeignKeyConstraint(['run_id'], ['eval_runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('run_id', 'variant', 'item')
    )
    # Prompt content is immutable: only status may change after a version is created.
    op.execute("""
    CREATE FUNCTION prompt_version_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.content IS DISTINCT FROM OLD.content OR NEW.variables IS DISTINCT FROM OLD.variables
         OR NEW.version <> OLD.version OR NEW.prompt_id <> OLD.prompt_id OR NEW.content_hash <> OLD.content_hash THEN
        RAISE EXCEPTION 'prompt versions are immutable';
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("CREATE TRIGGER trg_prompt_version_immutable BEFORE UPDATE ON prompt_versions FOR EACH ROW EXECUTE FUNCTION prompt_version_immutable()")


def downgrade() -> None:
    op.drop_table('eval_results')
    op.drop_index(op.f('ix_shadow_results_experiment_id'), table_name='shadow_results')
    op.drop_table('shadow_results')
    op.drop_index(op.f('ix_prompt_activations_prompt_id'), table_name='prompt_activations')
    op.drop_table('prompt_activations')
    op.drop_table('eval_runs')
    op.drop_index('ix_traces_time', table_name='traces')
    op.drop_index('ix_traces_team_time', table_name='traces')
    op.drop_index(op.f('ix_traces_parent_id'), table_name='traces')
    op.drop_index(op.f('ix_traces_experiment_id'), table_name='traces')
    op.drop_table('traces')
    op.drop_index(op.f('ix_reservations_request_id'), table_name='reservations')
    op.drop_index('ix_res_held', table_name='reservations', postgresql_where=sa.text("status = 'held'"))
    op.drop_table('reservations')
    op.drop_table('refunds')
    op.drop_table('refund_confirmations')
    op.drop_index('uq_prompt_active', table_name='prompt_versions', postgresql_where=sa.text("status = 'active'"))
    op.drop_table('prompt_versions')
    op.drop_table('prompt_permissions')
    op.drop_table('model_prices')
    op.drop_index('ix_ledger_time', table_name='ledger')
    op.drop_index('ix_ledger_team_time', table_name='ledger')
    op.drop_table('ledger')
    op.drop_table('experiments')
    op.drop_table('dataset_versions')
    op.drop_index('ix_cache_expiry', table_name='cache_entries')
    op.drop_table('cache_entries')
    op.drop_table('budget_periods')
    op.drop_index(op.f('ix_api_keys_team_id'), table_name='api_keys')
    op.drop_table('api_keys')
    op.drop_index(op.f('ix_agent_messages_session_id'), table_name='agent_messages')
    op.drop_table('agent_messages')
    op.drop_table('teams')
    op.drop_table('refund_policies')
    op.drop_index(op.f('ix_provider_models_provider'), table_name='provider_models')
    op.drop_table('provider_models')
    op.drop_table('prompts')
    op.drop_index(op.f('ix_orders_customer_id'), table_name='orders')
    op.drop_table('orders')
    op.drop_index('ix_health_model_time', table_name='health_events')
    op.drop_table('health_events')
    op.drop_table('fx_rates')
    op.drop_table('dead_letters')
    op.drop_table('datasets')
    op.drop_index(op.f('ix_audit_log_action'), table_name='audit_log')
    op.drop_table('audit_log')
    op.drop_table('agent_sessions')
    op.execute('DROP FUNCTION IF EXISTS prompt_version_immutable')
