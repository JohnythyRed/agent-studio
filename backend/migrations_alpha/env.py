"""Alembic environment of the alpha database (buildings, accounts)."""

from alembic import context
from sqlalchemy import create_engine

from app.alpha_db import AlphaBase
from app.config import get_settings

config = context.config
target_metadata = AlphaBase.metadata


def run_migrations() -> None:
    url = config.get_main_option("sqlalchemy.url") or get_settings().alpha_url
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run_migrations()
