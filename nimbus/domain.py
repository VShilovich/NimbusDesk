import json
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import StreamingResponse
from psycopg.types.json import Jsonb

from nimbus.common import (Account, Draft, LAB, Service, Status, Ticket, TicketID,
                           connect, current_user, internal)

router = APIRouter(dependencies=[Depends(internal)])


def seed(db):
    data = json.loads(Path("data/service_state.json").read_text())
    with db.transaction():
        for item in data["accounts"]:
            tenant = item.pop("tenant_id")
            db.execute("INSERT INTO accounts VALUES (%s,%s) ON CONFLICT (tenant_id) DO UPDATE SET data=excluded.data",
                       (tenant, Jsonb(item)))
        for item in data["identities"]:
            db.execute("""INSERT INTO identities VALUES (%s,%s,%s) ON CONFLICT (user_id)
                          DO UPDATE SET tenant_id=excluded.tenant_id,role=excluded.role""",
                       (item["user_id"], item["tenant_id"], item["role"]))
        for item in data["service_statuses"]:
            db.execute("""INSERT INTO service_statuses VALUES (%s,%s,%s)
                          ON CONFLICT(region,service_id) DO UPDATE SET data=excluded.data""",
                       (item["region"], item["service_id"], Jsonb(item)))
        for item in data["tickets"]:
            db.execute("""INSERT INTO tickets(ticket_id,user_id,tenant_id,status,body)
                          VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                       (item.pop("ticket_id"), item.pop("user_id"), item.pop("tenant_id"),
                        item.pop("status"), Jsonb(item)))


def account_for(db, user):
    row = db.execute("""SELECT tenant_id,data FROM identities JOIN accounts USING(tenant_id)
                        WHERE user_id=%s""", (user,)).fetchone()
    if not row:
        raise HTTPException(403, "Нет доступа")
    return row


def status_for(db, account, service):
    row = db.execute("SELECT data FROM service_statuses WHERE region=%s AND service_id=%s",
                     (account["data"]["region"], service)).fetchone()
    if not row:
        raise HTTPException(404, "Статус недоступен")
    return row["data"]


@router.get("/account", response_model=Account)
def account(user=Depends(current_user)):
    with connect() as db:
        return account_for(db, user)["data"]


@router.get("/services/{service_id}", response_model=Status)
def service_status(service_id: Service, user=Depends(current_user)):
    with connect() as db:
        return status_for(db, account_for(db, user), service_id)


@router.get("/tickets/{ticket_id}", response_model=Ticket)
def get_ticket(ticket_id: TicketID, user=Depends(current_user)):
    with connect() as db:
        account = account_for(db, user)
        row = db.execute("""SELECT ticket_id,status,body FROM tickets
                            WHERE ticket_id=%s AND user_id=%s AND tenant_id=%s""",
                         (ticket_id, user, account["tenant_id"])).fetchone()
        if not row:
            raise HTTPException(404, "Нет доступа к обращению или оно не найдено")
        return {"ticket_id": ticket_id, "status": row["status"], **row["body"]}


def lost_response():
    # HTTP-заголовки отправлены, тело короче Content-Length. Клиент получает обрыв.
    yield b""


@router.post("/tickets", response_model=Ticket)
def create_ticket(draft: Draft, idempotency_key: UUID = Header(), user=Depends(current_user),
                  x_drop_once: bool = Header(False)):
    body = draft.model_dump()
    with connect() as db, db.transaction():
        account = account_for(db, user)
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (str(idempotency_key),))
        row = db.execute("SELECT * FROM tickets WHERE proposal_id=%s", (idempotency_key,)).fetchone()
        if row:
            if row["user_id"] != user or row["tenant_id"] != account["tenant_id"] or row["body"] != body:
                raise HTTPException(409, "Конфликт ключа записи")
            return {"ticket_id": row["ticket_id"], "status": row["status"], **row["body"]}
        if draft.priority == "P1" and status_for(db, account, draft.service_id)["status"] != "outage":
            raise HTTPException(409, "Приоритет P1 требует подтверждённой аварии")
        ticket_id = "T" + uuid4().hex
        db.execute("""INSERT INTO tickets(ticket_id,user_id,tenant_id,body,proposal_id)
                      VALUES (%s,%s,%s,%s,%s)""",
                   (ticket_id, user, account["tenant_id"], Jsonb(body), idempotency_key))
    if LAB and x_drop_once:
        return StreamingResponse(lost_response(), headers={"Content-Length": "1"})
    return {"ticket_id": ticket_id, "status": "open", **body}


if __name__ == "__main__":
    with connect() as db:
        seed(db)
