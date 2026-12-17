import hashlib
import os
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from nimbus import edge_model
from nimbus.common import ROOT, SERVICE_KEY, TOKENS, connect
from nimbus.config import PRESET, PROMPT, RERANK, SETTINGS


def file_hash(*files):
    digest = hashlib.sha256()
    for file in files:
        digest.update(file.read_bytes())
    return digest.hexdigest()


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


sources = sorted(ROOT.glob("*.py")) + sorted(ROOT.glob("*.sql"))
settings_file = ROOT / "settings.yaml"
VERSION = {
    "code": file_hash(*sources, settings_file, Path("uv.lock")),
    "preset": PRESET,
    "prompt": text_hash(PROMPT + SETTINGS["file_check"] + SETTINGS["revise_draft"]),
    "corpus": file_hash(Path("data/knowledge.jsonl")),
    "model": os.getenv("LLM_MODEL"),
    "reranker": f"{edge_model.MODEL_ID}@{edge_model.REVISION}" if RERANK else None,
    "llm_timeout": os.getenv("LLM_TIMEOUT_SECONDS"),
    "settings": file_hash(settings_file),
    "schemas": file_hash(ROOT / "common.py", ROOT / "actions.py", ROOT / "tools.py"),
}


def redact(text):
    for secret in [*TOKENS.values(), SERVICE_KEY, os.getenv("LLM_API_KEY")]:
        if secret and secret != "local":
            text = text.replace(secret, "[redacted]")
    return text


def clean(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [clean(item) for item in value]
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    return value


def get_request(user, request_id):
    with connect() as db:
        return db.execute(
            "SELECT * FROM agent_requests WHERE owner = %s AND request_id = %s",
            (user, request_id),
        ).fetchone()


def register_request(db, rid, user, dialog, key, text):
    """Создать запрос или вернуть сохранённый результат повтора."""
    key_hash = text_hash(key) if key else None
    digest = text_hash(text) if key else None
    db.execute("INSERT INTO dialogs(owner, dialog) VALUES (%s, %s) ON CONFLICT DO NOTHING", (user, dialog))
    db.execute(
        """UPDATE agent_requests SET state = 'interrupted'
           WHERE owner = %s AND dialog = %s AND state = 'running'""",
        (user, dialog),
    )
    inserted = db.execute(
        """INSERT INTO agent_requests(request_id, owner, dialog, state, config, message_key, message_digest)
           VALUES (%s, %s, %s, 'running', %s, %s, %s)
           ON CONFLICT (owner, message_key) DO NOTHING""",
        (rid, user, dialog, Jsonb(VERSION), key_hash, digest),
    )
    if inserted.rowcount:
        return None

    saved = db.execute(
        """SELECT r.request_id, r.state, r.trace, m.answer
           FROM agent_requests r LEFT JOIN messages m USING (request_id)
           WHERE r.owner = %s AND r.dialog = %s AND r.message_key = %s AND r.message_digest = %s""",
        (user, dialog, key_hash, digest),
    ).fetchone()
    if not saved:
        raise HTTPException(409, "Ключ сообщения уже использован для другого запроса")
    return saved


def start_request(user, dialog, *, key=None, text=""):
    # Соединение удерживает блокировку диалога до завершения потока или подтверждения.
    db = connect()
    try:
        lock = db.execute(
            "SELECT pg_try_advisory_lock(hashtext(%s), hashtext(%s)) AS ok", (user, dialog)
        ).fetchone()
        if not lock["ok"]:
            raise HTTPException(409, "В этом диалоге уже есть активный запрос")
        rid = str(uuid4())
        with db.transaction():
            saved = register_request(db, rid, user, dialog, key, text)
        if saved:
            db.close()
            return None, str(saved["request_id"]), saved
        return db, rid, None
    except BaseException:
        db.close()
        raise


def finish(db, rid, state, trace, duration, first=None):
    db.execute("""UPDATE agent_requests SET state=%s,trace=%s,duration_ms=%s,first_text_ms=%s
                  WHERE request_id=%s""", (state, Jsonb(clean(trace)), duration, first, rid))


def retire_pending(db, user, dialog, text=None):
    # Даже если модель пропустит правку, старый черновик нельзя будет отправить.
    if text and text.strip(" .!").casefold() in {"да", "ок", "ok", "yes"}:
        return None
    return db.execute("""UPDATE proposals SET state='superseded'
                         WHERE owner=%s AND dialog=%s AND state='pending'
                         RETURNING id""", (user, dialog)).fetchone()


def save_answer(db, user, dialog, rid, question, answer, draft):
    db.execute("INSERT INTO messages(owner,dialog,request_id,question,answer) VALUES(%s,%s,%s,%s,%s)",
               (user, dialog, rid, question, answer))
    if draft:
        retire_pending(db, user, dialog)
        db.execute("""INSERT INTO proposals(id,owner,dialog,body,state)
                      VALUES(%s,%s,%s,%s,'pending')""",
                   (draft["id"], user, dialog, Jsonb(draft["body"])))
