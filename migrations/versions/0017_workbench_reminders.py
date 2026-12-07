"""Store child-requested workbench reminders."""
from alembic import op
from src.family.models import workbench_reminders

revision = '0017_workbench_reminders'
down_revision = '0016_workbench_projects'
branch_labels = None
depends_on = None


def upgrade():
    workbench_reminders.create(op.get_bind(), checkfirst=True)


def downgrade():
    workbench_reminders.drop(op.get_bind(), checkfirst=True)
