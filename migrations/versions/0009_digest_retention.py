"""Stage source-linked session summaries and remember completed retention sweeps."""
from alembic import op
from src.family.models import retention_runs, session_digests

revision = '0009_digest_retention'
down_revision = '0008_recording_preferences'
branch_labels = None
depends_on = None

def upgrade():
    for table in (session_digests, retention_runs):
        table.create(op.get_bind(), checkfirst=True)


def downgrade():
    for table in (retention_runs, session_digests):
        table.drop(op.get_bind(), checkfirst=True)
