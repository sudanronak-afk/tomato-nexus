"""Embeddings are computed when a similar question first arrives, not for every stored answer. That was a sixth of the gateway's work."""
import sqlalchemy as sa
from alembic import op

revision, down_revision, branch_labels, depends_on = "0005", "0004", None, None


def upgrade() -> None:
    op.alter_column("cache_entries", "embedding", nullable=True)
    op.add_column("cache_entries", sa.Column("question", sa.Text))


def downgrade() -> None:
    op.execute("DELETE FROM cache_entries WHERE embedding IS NULL")
    op.drop_column("cache_entries", "question")
    op.alter_column("cache_entries", "embedding", nullable=False)
