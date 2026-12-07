"""Local Vault binding and evidence-linked projects."""
from alembic import op
from src.family.models import inquiry_projects, project_sessions, project_steps, vault_connections

revision = '0002_obsidian_projects'
down_revision = '0001_family_context'
branch_labels = None
depends_on = None

TABLES = (vault_connections, inquiry_projects, project_sessions, project_steps)


def upgrade():
    for table in TABLES:
        table.create(op.get_bind(), checkfirst=True)


def downgrade():
    for table in reversed(TABLES):
        table.drop(op.get_bind(), checkfirst=True)
