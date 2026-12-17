from unittest.mock import patch

import numpy as np

from nimbus.common import connect
from tools.rebuild_memory import rebuild


def check(db):
    db.execute("SET LOCAL search_path TO pg_temp, public")
    db.execute("CREATE TEMP TABLE memory_facts (LIKE agent.memory_facts INCLUDING ALL)")
    db.execute("CREATE TEMP TABLE memory_index (LIKE agent.memory_index INCLUDING ALL)")
    assert db.execute("SELECT current_schema AS name").fetchone()["name"].startswith("pg_temp_")
    db.execute("""INSERT INTO memory_facts VALUES ('alice','os','Linux',2),
                  ('boris','os','macOS',1), ('alice','old',NULL,2)""")
    db.execute("""INSERT INTO memory_index VALUES ('alice','old',1,array_fill(1::real, ARRAY[768])),
                  ('alice','os',1,array_fill(1::real, ARRAY[768]))""")
    sql = "SELECT owner,name,version FROM memory_index ORDER BY owner,name"
    before = db.execute(sql).fetchall()
    with patch("tools.rebuild_memory.embed_chunks", side_effect=RuntimeError("test")):
        try:
            rebuild(db)
        except RuntimeError as exc:
            assert str(exc) == "test"
    assert db.execute(sql).fetchall() == before
    with patch("tools.rebuild_memory.embed_chunks", return_value=np.ones((2, 768), dtype=np.float32)):
        assert rebuild(db) == 2
        assert rebuild(db) == 2
    assert db.execute(sql).fetchall() == [
        {"owner": "alice", "name": "os", "version": 2},
        {"owner": "boris", "name": "os", "version": 1},
    ]


if __name__ == "__main__":
    with connect() as db, db.transaction(force_rollback=True):
        check(db)
    print("OK восстановление памяти, устаревшие векторы, откат при отказе модели")
