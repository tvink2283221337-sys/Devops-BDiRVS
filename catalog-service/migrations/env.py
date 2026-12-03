from alembic import context
from sqlalchemy.engine import make_url

from app.config import Settings
from app.database import make_engine
from app.models import Base


def migrate() -> None:
    database_url = Settings.from_env().database_url
    if context.is_offline_mode():
        context.configure(url=make_url(database_url), target_metadata=Base.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = make_engine(database_url)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


migrate()
