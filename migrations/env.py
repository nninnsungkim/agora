import os
from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from src.family.models import metadata

url = os.environ.get('AGORA_DATABASE_URL')
if not url:
    raise RuntimeError('Set AGORA_DATABASE_URL in the server environment.')
if context.is_offline_mode():
    context.configure(url=url, target_metadata=metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url, hide_parameters=True, poolclass=NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata)
        with context.begin_transaction():
            context.run_migrations()
