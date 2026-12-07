"""Keep the selected pilot language across app and server restarts."""
from alembic import op
from src.family.models import family_preferences

revision = '0004_family_preferences'
down_revision = '0003_saved_plans'
branch_labels = None
depends_on = None


def upgrade():
    family_preferences.create(op.get_bind(), checkfirst=True)


def downgrade():
    family_preferences.drop(op.get_bind(), checkfirst=True)
