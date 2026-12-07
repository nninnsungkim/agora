"""Add milestones, parent-recorded attempts and parent feedback to projects."""
from alembic import op
from src.family.models import project_notes

revision = '0006_project_notes'
down_revision = '0005_child_profiles'
branch_labels = None
depends_on = None


def upgrade():
    project_notes.create(op.get_bind(), checkfirst=True)


def downgrade():
    project_notes.drop(op.get_bind(), checkfirst=True)
