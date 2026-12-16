from sqlalchemy import JSON, Text
from sqlalchemy.dialects import postgresql
from sqlalchemy.types import TypeDecorator

# Native JSONB on PostgreSQL, standard JSON on SQLite for local integration tests.
JsonDocument = JSON().with_variant(postgresql.JSONB(), "postgresql")


class StringList(TypeDecorator):
    """Stores a list of strings as PostgreSQL TEXT[] and as JSON on SQLite."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(postgresql.ARRAY(Text()))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value, dialect):
        if value is None:
            return []
        return [str(item) for item in value]

    def process_result_value(self, value, dialect):
        if value is None:
            return []
        return list(value)
