import logging

from alembic import context

from app import models
from app.config import lending_database_url
from app.db import create_lending_engine

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
target_metadata = models.Base.metadata

if context.is_offline_mode():
    context.configure(dialect_name="postgresql", target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_lending_engine(lending_database_url())
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
