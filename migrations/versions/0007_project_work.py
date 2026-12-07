"""Persist occasional project offers and version attachments."""
from alembic import op
from src.family.models import project_artifacts, project_offers

revision = '0007_project_work'
down_revision = '0006_project_notes'
branch_labels = None
depends_on = None


def upgrade():
    for table in (project_offers, project_artifacts):
        table.create(op.get_bind(), checkfirst=True)


def downgrade():
    for table in (project_artifacts, project_offers):
        table.drop(op.get_bind(), checkfirst=True)
