import os
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, HTTPException

from nimbus.common import LAB, ROOT, SERVICE, SERVICE_KEY, TOKENS, connect

if SERVICE == "agent":
    from nimbus.api import router
    if LAB and os.getenv("NIMBUS_MOCK") == "1":
        from nimbus import agent
        from tools.mock_agent import model_stream
        agent.model_stream = model_stream
elif SERVICE == "domain":
    from nimbus.domain import router, seed
else:
    raise RuntimeError("Unknown SERVICE_NAME")


@asynccontextmanager
async def lifespan(app):
    if not SERVICE_KEY or not TOKENS:
        raise RuntimeError("Run make env and recreate the API containers")
    with connect() as db:
        db.execute((ROOT / f"{SERVICE}.sql").read_text())
        if SERVICE == "domain":
            seed(db)
    yield


app = FastAPI(title=f"NimbusDesk · {SERVICE}", lifespan=lifespan)
app.include_router(router)


@app.get("/health")
def health():
    try:
        with connect() as db:
            row = db.execute("""SELECT current_schema AS schema, extversion,
                                vector_dims('[1,2]'::vector) AS dims
                                FROM pg_extension WHERE extname='vector'""").fetchone()
    except psycopg.Error:
        raise HTTPException(503, "PostgreSQL недоступен") from None
    if not row or row["schema"] != SERVICE or row["dims"] != 2:
        raise HTTPException(503, "Проверьте схему БД и pgvector")
    return {"service": SERVICE, "status": "ok", "schema": SERVICE, "pgvector": row["extversion"]}
