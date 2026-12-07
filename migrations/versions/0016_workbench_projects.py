"""Keep workbench projects, their conversations and family gallery selections."""
from alembic import op
from src.family.models import workbench_chats, workbench_gallery, workbench_projects

revision = '0016_workbench_projects'
down_revision = '0015_workbench_outputs'
branch_labels = None
depends_on = None


def upgrade():
    for table in (workbench_projects, workbench_chats, workbench_gallery):
        table.create(op.get_bind(), checkfirst=True)


def downgrade():
    for table in (workbench_gallery, workbench_chats, workbench_projects):
        table.drop(op.get_bind(), checkfirst=True)
