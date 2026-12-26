import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("BROCHURE_DATA_DIR", str(Path(__file__).resolve().parent.parent / "data"))
from alembic import context
from sqlalchemy import engine_from_config, pool
from app import config
from app.db import Base
from app import models  # noqa

cfg = context.config
cfg.set_main_option("sqlalchemy.url", config.DATABASE_URL)
target_metadata = Base.metadata

def run_migrations_offline():
    context.configure(url=config.DATABASE_URL, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()

def run_migrations_online():
    connectable = engine_from_config(cfg.get_section(cfg.config_ini_section),
                                     prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
