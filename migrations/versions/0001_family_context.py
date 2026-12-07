"""Versioned text evidence, context graph, durable compilation queue."""
from alembic import op
from sqlalchemy import text
from src.family.models import metadata

revision = '0001_family_context'
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    metadata.create_all(bind)
    if bind.dialect.name == 'postgresql':
        op.execute(text("CREATE INDEX fc_source_fts ON fc_sources USING gin (to_tsvector('english', text))"))
        op.execute(text("CREATE INDEX fc_claim_fts ON fc_claims USING gin (to_tsvector('english', text))"))

def downgrade():
    metadata.drop_all(op.get_bind())
