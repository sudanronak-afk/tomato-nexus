"""The word check now recognises more paraphrases, so the similarity threshold can be lower. Teams that chose their own value keep it."""
from alembic import op

revision, down_revision, branch_labels, depends_on = "0004", "0003", None, None


def _change(old: str, new: str) -> None:
    op.alter_column("teams", "cache_threshold", server_default=new)
    op.execute(f"UPDATE teams SET cache_threshold = {new} WHERE cache_threshold = {old}")


def upgrade() -> None:
    _change("0.87", "0.72")


def downgrade() -> None:
    _change("0.72", "0.87")
