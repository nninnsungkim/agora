"""Store immutable preview versions and their turn links."""
from alembic import op
from src.family.models import workbench_outputs

revision = '0015_workbench_outputs'
down_revision = '0014_workbench_turns'
branch_labels = None
depends_on = None


def upgrade():
    workbench_outputs.create(op.get_bind(), checkfirst=True)


def downgrade():
    workbench_outputs.drop(op.get_bind(), checkfirst=True)
