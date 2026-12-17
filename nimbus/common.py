import os
import secrets
from pathlib import Path
from typing import Annotated, Literal

import psycopg
from fastapi import Header, HTTPException
from psycopg.rows import dict_row
from pydantic import ConfigDict, Field, create_model

ROOT = Path(__file__).parent
SERVICE = os.environ.get("SERVICE_NAME")
TOKENS = {}
for pair in os.environ.get("NIMBUS_TOKENS", "").split():
    owner, token = pair.split(":", 1)
    if not token or token in TOKENS.values():
        raise ValueError("Duplicate or empty user token")
    TOKENS[owner] = token

SERVICE_KEY = os.getenv("NIMBUS_SERVICE_KEY")
LAB = os.getenv("NIMBUS_LAB") == "1" and os.getenv("PGDATABASE") == "nimbusdesk_lab"


def connect():
    return psycopg.connect(autocommit=True, row_factory=dict_row, connect_timeout=3,
                           options="-c statement_timeout=5000")


def current_user(authorization: str = Header("")):
    for name, value in TOKENS.items():
        if secrets.compare_digest(authorization.encode(), f"Bearer {value}".encode()):
            return name
    raise HTTPException(401, "Недействительный токен")


def internal(x_service_key: str = Header("")):
    if not SERVICE_KEY or not secrets.compare_digest(x_service_key.encode(), SERVICE_KEY.encode()):
        raise HTTPException(403, "Требуется сервисный ключ")


def schema(model_name, **fields):
    return create_model(model_name, __config__=ConfigDict(extra="forbid", str_strip_whitespace=True), **fields)


Service = Literal["upload", "search", "auth"]
Short = Annotated[str, Field(min_length=1, max_length=160)]
Text = Annotated[str, Field(min_length=1, max_length=1800)]
TicketID = Annotated[str, Field(pattern=r"^T[A-Za-z0-9-]{1,48}$")]
Priority = Literal["P1", "P2", "P3"]
Draft = schema("Draft", service_id=Service, subject=Short, description=Text, priority=Priority)
Ticket = schema("Ticket", ticket_id=TicketID, status=str, service_id=Service,
                subject=str, description=str, priority=Priority)
Account = schema("Account", name=str, plan=str, region=str,
                 storage_used_gib=float, storage_limit_gib=float)
Status = schema("Status", region=str, service_id=Service, status=str,
                incident_id=str | None, description=str)
