"""Exercise the actual Alembic operations without a live PostgreSQL server."""
from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa

from database.models import PadRelation


def test_relations_migration_roundtrip(monkeypatch):
    migration = import_module("migrations.versions.f542c0ffee542_pad_relations")
    with sa.create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS pad_ws")
        conn.exec_driver_sql("CREATE TABLE pad_ws.pads (id UUID PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO pad_ws.pads VALUES ('keep')")
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(conn)))
        migration.upgrade()
        migration.upgrade()
        inspector = sa.inspect(conn)
        table = PadRelation.__table__
        args = dict(table_name=table.name, schema=table.schema)
        assert [(c["name"], c["nullable"]) for c in inspector.get_columns(**args)] == [
            (c.name, c.nullable) for c in table.columns
        ]
        assert inspector.get_pk_constraint(**args)["constrained_columns"] == ["id"]
        assert [(i["name"], i["column_names"]) for i in inspector.get_indexes(**args)] == [
            (i.name, list(i.columns.keys())) for i in table.indexes
        ]
        assert [u["column_names"] for u in inspector.get_unique_constraints(**args)] == [
            list(c.columns.keys()) for c in table.constraints if isinstance(c, sa.UniqueConstraint)
        ]
        assert {c["sqltext"] for c in inspector.get_check_constraints(**args)} == {
            str(c.sqltext) for c in table.constraints if isinstance(c, sa.CheckConstraint)
        }
        assert {(fk["constrained_columns"][0], fk["referred_table"], fk["options"]["ondelete"])
                for fk in inspector.get_foreign_keys(**args)} == {
            ("source", "pads", "CASCADE"), ("target", "pads", "CASCADE")
        }
        migration.downgrade()
        migration.downgrade()
        assert not sa.inspect(conn).has_table(**args)
        assert conn.exec_driver_sql("SELECT id FROM pad_ws.pads").scalar_one() == "keep"
        migration.upgrade()
        assert sa.inspect(conn).has_table(**args)
