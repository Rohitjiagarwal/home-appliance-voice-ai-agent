"""Database repository package for PostgreSQL and MongoDB (plus local SQLite/memory mode)."""

from voice_agent.db.base import DocumentStore, DuplicateSlotError, RelationalStore

__all__ = ["DocumentStore", "DuplicateSlotError", "RelationalStore", "create_stores"]


def create_stores(settings):
    """Instantiate configured relational + document stores."""
    if settings.db_backend == "postgres_mongo":
        from voice_agent.db.mongo_store import MongoDocumentStore
        from voice_agent.db.postgres_store import PostgresRelationalStore

        return PostgresRelationalStore(settings.postgres_dsn), MongoDocumentStore(
            settings.mongodb_uri, settings.mongodb_db
        )
    if settings.db_backend == "memory":
        from voice_agent.db.memory_store import InMemoryMongoStore, SqliteRelationalStore

        return SqliteRelationalStore(), InMemoryMongoStore()
    raise ValueError(f"Unsupported DB_BACKEND: {settings.db_backend!r}")
