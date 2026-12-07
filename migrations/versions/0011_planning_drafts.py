"""Resumable parent planning dialogues, separate from family conversations."""
from alembic import op
from src.family.models import planning_drafts

revision = '0011_planning_drafts'
down_revision = '0010_child_notebooks'
branch_labels = None
depends_on = None


def upgrade():
    planning_drafts.create(op.get_bind(), checkfirst=True)


def downgrade():
    planning_drafts.drop(op.get_bind(), checkfirst=True)
