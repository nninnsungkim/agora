"""Parent-only onboarding notes and a single child-workbench handoff."""
from alembic import op
from src.family.models import workbench_onboarding

revision = '0019_workbench_onboarding'
down_revision = '0018_workbench_checkins'
branch_labels = None
depends_on = None


def upgrade():
    workbench_onboarding.create(op.get_bind(), checkfirst=True)


def downgrade():
    workbench_onboarding.drop(op.get_bind(), checkfirst=True)
