"""Keep a family's coaching and review choices across sessions."""
from alembic import op
from src.family.models import recording_preferences

revision = '0008_recording_preferences'
down_revision = '0007_project_work'
branch_labels = None
depends_on = None


def upgrade():
    recording_preferences.create(op.get_bind(), checkfirst=True)


def downgrade():
    recording_preferences.drop(op.get_bind(), checkfirst=True)
