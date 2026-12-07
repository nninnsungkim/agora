"""Keep explicitly selected family session plans across a restart."""
from alembic import op
from src.family.models import saved_plans

revision = '0003_saved_plans'
down_revision = '0002_obsidian_projects'
branch_labels = None
depends_on = None


def upgrade():
    saved_plans.create(op.get_bind(), checkfirst=True)


def downgrade():
    saved_plans.drop(op.get_bind(), checkfirst=True)
