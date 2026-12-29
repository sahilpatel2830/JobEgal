"""Online SQLite migrations share the application connection policy."""

from alembic import context
from filelock import FileLock

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.models import Base

cfg = Settings()
engine = make_engine(cfg)
with (
    FileLock(str(cfg.jobegal_db.resolve()) + ".lock", timeout=0),
    engine.connect() as connection,
):
    context.configure(
        connection=connection, target_metadata=Base.metadata, render_as_batch=True
    )
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
