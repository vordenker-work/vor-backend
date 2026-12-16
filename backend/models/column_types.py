from sqlalchemy import JSON, Text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import ColumnElement
from sqlalchemy.types import TypeDecorator

# Native JSONB on PostgreSQL, standard JSON on SQLite for local integration tests.
JsonDocument = JSON().with_variant(postgresql.JSONB(), "postgresql")
OptionalSnapshot = JSON(none_as_null=True).with_variant(postgresql.JSONB(none_as_null=True), "postgresql")


class EmptySkills(ColumnElement):
    inherit_cache = True


@compiles(EmptySkills, "postgresql")
def empty_array(element, compiler, **kwargs):
    return "'{}'::text[]"


@compiles(EmptySkills)
def empty_json(element, compiler, **kwargs):
    return "'[]'"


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
