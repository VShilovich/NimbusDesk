import os
from uuid import UUID

import httpx
from fastapi import HTTPException

from nimbus.common import (Account, Draft, LAB, SERVICE_KEY, Service, Status,
                           TOKENS, Ticket, TicketID, schema)
from nimbus.config import SETTINGS

NoArgs = schema("NoArgs")
StatusArgs = schema("StatusArgs", service_id=Service)
TicketArgs = schema("TicketArgs", ticket_id=TicketID)
WriteArgs = schema("WriteArgs", proposal_id=UUID, body=Draft)
CONTRACTS = {
    "get_account": ("GET", "/account", NoArgs, Account),
    "get_service_status": ("GET", "/services/{service_id}", StatusArgs, Status),
    "get_ticket": ("GET", "/tickets/{ticket_id}", TicketArgs, Ticket),
    "create_ticket": ("POST", "/tickets", WriteArgs, Ticket),
}


async def domain_call(user, name, args, trace, *, confirmed=False, drop=False):
    if name not in CONTRACTS:
        raise HTTPException(403, "Вызов запрещён")
    method, route, inputs, outputs = CONTRACTS[name]
    if method != "GET" and not confirmed:
        raise HTTPException(403, "Требуется подтверждение")

    params = inputs.model_validate(args).model_dump(mode="json")
    path = route.format(**params)
    headers = {"Authorization": "Bearer " + TOKENS[user], "X-Service-Key": SERVICE_KEY}
    body = None
    if name == "create_ticket":
        headers["Idempotency-Key"] = params["proposal_id"]
        body = params["body"]
        if LAB and drop:
            headers["X-Drop-Once"] = "true"

    event = {"tool": name, "args": params}
    trace.append(event)
    try:
        async with httpx.AsyncClient(base_url=os.environ["DOMAIN_URL"], trust_env=False,
                                     timeout=SETTINGS["http_timeout"]) as client:
            response = await client.request(method, path, headers=headers, json=body)
    except httpx.RequestError as exc:
        event["error"] = type(exc).__name__
        raise
    event["http"] = response.status_code
    if response.status_code == 404:
        event["result"] = {"error": "Нет доступа или запись отсутствует"}
    elif response.status_code == 409:
        raise HTTPException(409, "Конфликт записи или приоритета")
    else:
        response.raise_for_status()
        event["result"] = outputs.model_validate(response.json()).model_dump()
    return event["result"]


async def confirm(db, user, dialog, proposal_id, key, trace, drop):
    row = db.execute("""SELECT * FROM proposals WHERE id=%s AND owner=%s AND dialog=%s""",
                     (proposal_id, user, dialog)).fetchone()
    if not row:
        raise HTTPException(404, "Предложение не найдено")
    if row["state"] == "superseded":
        raise HTTPException(409, "Черновик устарел. Подтвердите новый вариант или запросите новый черновик.")
    if row["confirmation_key"] and row["confirmation_key"] != key:
        raise HTTPException(409, "Используйте исходный ключ подтверждения")
    trace.append({"event": "confirm", "proposal": str(proposal_id), "previous": row["state"]})
    if row["ticket_id"]:
        return row["ticket_id"]
    # Сначала фиксируем согласие. Повтор после обрыва использует тот же UUID.
    db.execute("UPDATE proposals SET state='confirmed', confirmation_key=%s WHERE id=%s",
               (key, proposal_id))
    result = await domain_call(user, "create_ticket", {"proposal_id": proposal_id, "body": row["body"]},
                               trace, confirmed=True, drop=drop)
    db.execute("UPDATE proposals SET state='sent', ticket_id=%s WHERE id=%s",
               (result["ticket_id"], proposal_id))
    return result["ticket_id"]
