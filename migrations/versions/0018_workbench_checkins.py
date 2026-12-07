"""Remember a child's choice about a project check-in."""
from alembic import op
from src.family.models import workbench_checkins

revision = '0018_workbench_checkins'
down_revision = '0017_workbench_reminders'
branch_labels = None
depends_on = None


def upgrade():
    workbench_checkins.create(op.get_bind(), checkfirst=True)


def downgrade():
    workbench_checkins.drop(op.get_bind(), checkfirst=True)
