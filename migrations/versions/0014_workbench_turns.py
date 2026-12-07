"""Store locally rehearsed child workbench conversations."""
from alembic import op
from src.family.models import workbench_turns

revision = '0014_workbench_turns'
down_revision = '0013_planning_voice_usage'
branch_labels = None
depends_on = None


def upgrade():
    workbench_turns.create(op.get_bind(), checkfirst=True)


def downgrade():
    workbench_turns.drop(op.get_bind(), checkfirst=True)
