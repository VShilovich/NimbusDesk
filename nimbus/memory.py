"""История диалога и поиск актуальных фактов пользователя."""
from pgvector.psycopg import register_vector
from psycopg.types.json import Jsonb

from nimbus.common import connect
from nimbus.config import SETTINGS


def list_facts(user):
    with connect() as db:
        return db.execute(
            """SELECT name, value, version FROM memory_facts
               WHERE owner = %s AND value IS NOT NULL ORDER BY name""",
            (user,),
        ).fetchall()


def dialog_messages(user, dialog):
    """Полная история для команды ./desk history."""
    with connect() as db:
        return db.execute(
            """SELECT question, answer, request_id FROM messages
               WHERE owner = %s AND dialog = %s ORDER BY id""",
            (user, dialog),
        ).fetchall()


def history(db, user, dialog):
    """Последние реплики, которые ещё можно передать модели."""
    rows = db.execute("""SELECT question,answer FROM messages m
                         JOIN dialogs d USING(owner,dialog)
                         JOIN agent_requests r USING(owner,dialog,request_id)
                         WHERE owner=%s AND dialog=%s AND (d.context_after IS NULL OR r.started>d.context_after)
                         ORDER BY id DESC LIMIT %s""",
                      (user, dialog, SETTINGS["history_pairs"])).fetchall()
    return rows[::-1]


def invalidate_history(db, user, name):
    # Не подмешиваем ответы со старой версией факта. История остаётся доступной через CLI.
    db.execute("""UPDATE dialogs d SET context_after=clock_timestamp()
                  WHERE owner=%s AND EXISTS (
                      SELECT 1 FROM agent_requests r WHERE r.owner=d.owner AND r.dialog=d.dialog
                      AND (r.state='running' OR r.trace @> %s))""",
               (user, Jsonb([{"event": "context", "facts": [{"name": name}]}])))


def remember(user, name, value):
    from nimbus.embeddings import embed_chunks
    vector = embed_chunks([{"title": name, "text": value}])[0]
    with connect() as db, db.transaction():
        register_vector(db)
        row = db.execute("""INSERT INTO memory_facts VALUES(%s,%s,%s,1)
                            ON CONFLICT(owner,name) DO UPDATE SET value=excluded.value,
                            version=memory_facts.version+1 RETURNING version""",
                         (user, name, value)).fetchone()
        db.execute("""INSERT INTO memory_index VALUES(%s,%s,%s,%s)
                      ON CONFLICT(owner,name) DO UPDATE SET version=excluded.version,
                      embedding=excluded.embedding""", (user, name, row["version"], vector))
        invalidate_history(db, user, name)
        return row


def forget(user, name, stale):
    with connect() as db, db.transaction():
        db.execute("UPDATE memory_facts SET value=NULL,version=version+1 WHERE owner=%s AND name=%s",
                   (user, name))
        invalidate_history(db, user, name)
        if not stale:
            db.execute("DELETE FROM memory_index WHERE owner=%s AND name=%s", (user, name))


def context(db, user, dialog, vector):
    facts = db.execute(
        """SELECT name, value FROM memory_index
           JOIN memory_facts USING (owner, name, version)
           WHERE owner = %s AND value IS NOT NULL
           ORDER BY embedding <=> %s LIMIT %s""",
        (user, vector, SETTINGS["memory_top_k"]),
    ).fetchall()
    return facts, history(db, user, dialog)
