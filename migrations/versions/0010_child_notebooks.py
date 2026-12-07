"""Child notebook projections and compilation-time topic aliases."""
from alembic import op
from src.family.models import claim_topics, memory_documents

revision = '0010_child_notebooks'
down_revision = '0009_digest_retention'
branch_labels = None
depends_on = None


def upgrade():
    for table in (claim_topics, memory_documents):
        table.create(op.get_bind(), checkfirst=True)


def downgrade():
    for table in (memory_documents, claim_topics):
        table.drop(op.get_bind(), checkfirst=True)
