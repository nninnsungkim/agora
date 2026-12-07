"""Admission limits for parent planning voice, independent of final plans."""
from alembic import op
from src.family.models import planning_voice_usage

revision = '0013_planning_voice_usage'
down_revision = '0012_planning_usage'
branch_labels = None
depends_on = None


def upgrade():
    planning_voice_usage.create(op.get_bind(), checkfirst=True)


def downgrade():
    planning_voice_usage.drop(op.get_bind(), checkfirst=True)
