"""Durable reservations for completed-plan generation."""
from alembic import op
from src.family.models import planning_usage

revision = '0012_planning_usage'
down_revision = '0011_planning_drafts'
branch_labels = None
depends_on = None


def upgrade():
    planning_usage.create(op.get_bind(), checkfirst=True)


def downgrade():
    planning_usage.drop(op.get_bind(), checkfirst=True)
