import argparse
import json
import re
from pathlib import Path

from pgvector.psycopg import register_vector

from nimbus import common, reranker
from nimbus.config import RERANK, SETTINGS
from nimbus.embeddings import embed_chunks, embed_query
from nimbus.load_model import REVISION


CORPUS = Path("data/knowledge.jsonl")
SCHEMA = Path(__file__).with_name("knowledge.sql")


def read_jsonl(path):
    with path.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                yield json.loads(line)


def public_documents(records):
    documents = []
    for doc in records:
        if doc["scope"] != "public" or doc["status"] != "current":
            continue
        if doc["tenant_id"] is not None or not doc["text"].strip():
            raise ValueError(f"Некорректный публичный документ {doc['document_id']}")
        documents.append(doc)
    if not documents:
        raise ValueError("Нет действующих публичных документов. Индекс сохранён.")
    return documents


def split_document(doc, limit=800):
    if limit < 1:
        raise ValueError("Размер фрагмента должен быть положительным")
    text = doc["text"]
    start = 0
    chunks = []
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            space = text.rfind(" ", start, end)
            if space > start:
                end = space + 1
        chunks.append({
            "document_id": doc["document_id"],
            "version": doc["version"],
            "chunk_id": len(chunks),
            "start": start,
            "end": end,
            "title": doc["title"],
            "text": text[start:end],
        })
        start = end
    return chunks


def index_documents(db, records):
    documents = public_documents(records)
    chunks = []
    for doc in documents:
        chunks.extend(split_document(doc))
    vectors = embed_chunks(chunks)

    # Меняем весь небольшой публичный корпус одной транзакцией.
    with db.transaction():
        db.execute(SCHEMA.read_text(encoding="utf-8"))
        db.execute("LOCK TABLE knowledge_documents IN SHARE ROW EXCLUSIVE MODE")
        db.execute("DELETE FROM knowledge_documents")
        for doc in documents:
            db.execute(
                """INSERT INTO knowledge_documents
                   (document_id, version, title, source_kind, body, model_revision)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (doc["document_id"], doc["version"], doc["title"],
                 doc["source_kind"], doc["text"], REVISION),
            )
        for chunk, vector in zip(chunks, vectors, strict=True):
            db.execute(
                """INSERT INTO knowledge_chunks
                   (document_id, version, chunk_id, start_char, end_char, embedding)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (chunk["document_id"], chunk["version"], chunk["chunk_id"],
                 chunk["start"], chunk["end"], vector),
            )
    return len(documents), len(chunks)


def search_knowledge(db, query, top_k=5, *, vector=None):
    if not query.strip() or not 1 <= top_k <= 50:
        raise ValueError("Нужны непустой запрос и top_k от 1 до 50")
    if vector is None:
        vector = embed_query(query)
    codes = re.findall(r"\bNOTE-\d+\b", query.upper())
    return db.execute(
        """SELECT document_id, version, chunk_id, title, source_kind,
                  CASE WHEN source_kind = 'manual'
                       THEN substring(body FROM start_char + 1 FOR end_char - start_char)
                  END AS text,
                  1 - (embedding <=> %s) AS score
           FROM knowledge_chunks JOIN knowledge_documents USING (document_id, version)
           WHERE model_revision = %s
           ORDER BY (source_kind = 'imported_note' AND EXISTS (
               SELECT 1 FROM unnest(%s::text[]) AS code
               WHERE upper(body) ~ ('\\m' || code || '\\M')
           )) DESC, score DESC, document_id, chunk_id LIMIT %s""",
        (vector, REVISION, codes, top_k),
    ).fetchall()


def select_sources(query, candidates, top_k, *, rerank=RERANK):
    allowed = []
    filtered = []
    for row in candidates:
        if row["source_kind"] == "manual" and row["text"]:
            allowed.append(row)
        else:
            filtered.append({"document_id": row["document_id"], "version": row["version"],
                             "chunk_id": row["chunk_id"]})
    if rerank:
        allowed = reranker.rank(query, allowed, SETTINGS["rerank_max_length"])
    return allowed[:top_k], filtered


def retrieve(db, query, top_k, *, vector=None):
    limit = max(top_k, SETTINGS["candidate_count"])
    candidates = search_knowledge(db, query, limit, vector=vector)
    return select_sources(query, candidates, top_k)


def connect():
    db = common.connect()
    register_vector(db)
    return db


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--index", action="store_true")
    action.add_argument("--query")
    args = parser.parse_args()
    with connect() as db:
        if args.index:
            docs, chunks = index_documents(db, read_jsonl(CORPUS))
            print(f"Проиндексировано документов: {docs}, фрагментов: {chunks}")
        else:
            hits, filtered = retrieve(db, args.query, SETTINGS["top_k"])
            print(json.dumps({"rerank": RERANK, "hits": hits, "filtered": filtered},
                             ensure_ascii=False, indent=2))
