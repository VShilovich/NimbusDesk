"""Полная пересборка индекса для небольшого учебного набора."""
from pgvector.psycopg import register_vector

from nimbus.common import connect
from nimbus.embeddings import embed_chunks


def rebuild(db):
    register_vector(db)
    with db.transaction():
        # Записи памяти блокируются до переключения индекса, чтения остаются доступны.
        db.execute("LOCK TABLE memory_facts, memory_index IN SHARE ROW EXCLUSIVE MODE")
        facts = db.execute("""SELECT owner, name, value, version FROM memory_facts
                              WHERE value IS NOT NULL ORDER BY owner, name""").fetchall()
        db.execute("DELETE FROM memory_index")
        for start in range(0, len(facts), 8):
            batch = facts[start:start + 8]
            chunks = [{"title": fact["name"], "text": fact["value"]} for fact in batch]
            for fact, vector in zip(batch, embed_chunks(chunks), strict=True):
                db.execute("INSERT INTO memory_index VALUES(%s,%s,%s,%s)",
                           (fact["owner"], fact["name"], fact["version"], vector))
    return len(facts)


if __name__ == "__main__":
    with connect() as db:
        print("Проиндексировано фактов:", rebuild(db))
