"""Store the age a parent supplies for session planning."""
from alembic import op
from src.family.models import child_profiles

revision = '0005_child_profiles'
down_revision = '0004_family_preferences'
branch_labels = None
depends_on = None


def upgrade():
    child_profiles.create(op.get_bind(), checkfirst=True)


def downgrade():
    child_profiles.drop(op.get_bind(), checkfirst=True)
