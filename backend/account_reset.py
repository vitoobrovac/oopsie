"""Confirm signed-in account resets and remove owner-scoped data."""

import os
import re
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException

BUCKET = "receipt-scan-feedback"
PHOTO_NAME = re.compile(r"[0-9a-f-]{36}\.(?:jpg|png|webp)")


def reset_service(client: httpx.AsyncClient):
    key = (os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not key:
        raise HTTPException(503, "Account reset is unavailable because the Oopsie API is missing its Supabase server key.")
    if not re.fullmatch(r"sb_secret_[A-Za-z0-9_-]+|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", key):
        raise HTTPException(503, "The Oopsie API has an invalid Supabase server key. Copy the full key from Supabase into the API environment.")
    headers = {"apikey": key}
    if key.startswith("eyJ"):
        headers["Authorization"] = "Bearer " + key
    return httpx.AsyncClient(base_url=client.base_url.join("/"), headers=headers, timeout=12)


async def send(client, method, path, **kwargs):
    try:
        return await client.request(method, path, **kwargs)
    except httpx.RequestError as error:
        raise HTTPException(503, "The account service is unavailable. Try again.") from error


async def reset_user(client):
    response = await send(client, "GET", str(client.base_url.join("/auth/v1/user")))
    if response.status_code in (401, 403):
        raise HTTPException(401, "Sign in again to reset your data.")
    if response.is_error:
        raise HTTPException(503, "Could not verify your account. Try again.")
    return response.json()


async def request_reset(client):
    user = await reset_user(client)
    owner = str(UUID(user["id"]))
    request_id = str(uuid4())
    expires = datetime.now(timezone.utc) + timedelta(minutes=15)
    async with reset_service(client) as service:
        pending = await send(service, "POST", "/rest/v1/account_reset_requests",
                             params={"on_conflict": "user_id"},
                             headers={"Prefer": "resolution=merge-duplicates"}, json={
                                 "user_id": owner, "email": user.get("email") or "",
                                 "request_id": request_id, "expires_at": expires.isoformat(),
                                 "completed_at": None,
                             })
        if pending.is_error:
            raise HTTPException(503, "Account reset needs migration 014 and a valid Supabase server key.")
    return {"request_id": request_id}


async def remove_feedback(service, owner, reset_at):
    paths = []
    offset = 0
    while True:
        response = await send(service, "POST", "/storage/v1/object/list/" + BUCKET,
                              json={"prefix": owner, "limit": 100, "offset": offset,
                                    "sortBy": {"column": "name", "order": "asc"}})
        if response.is_error:
            raise HTTPException(503, "Could not remove submitted receipt photos. Retry this reset.")
        rows = response.json()
        for row in rows:
            if PHOTO_NAME.fullmatch(row["name"]) and row.get("created_at"):
                if datetime.fromisoformat(row["created_at"]) <= reset_at:
                    paths.append(owner + "/" + row["name"])
        if len(rows) < 100:
            break
        offset += len(rows)
    for index in range(0, len(paths), 100):
        response = await send(service, "DELETE", "/storage/v1/object/" + BUCKET,
                              json={"prefixes": paths[index:index + 100]})
        if response.is_error:
            raise HTTPException(503, "Could not remove submitted receipt photos. Retry this reset.")


async def confirm_reset(client, request_id: UUID):
    user = await reset_user(client)
    owner = str(UUID(user["id"]))
    async with reset_service(client) as service:
        filters = {
            "user_id": "eq." + owner, "request_id": "eq." + str(request_id),
        }
        pending = await send(service, "GET", "/rest/v1/account_reset_requests", params={
            **filters, "select": "expires_at,completed_at",
        })
        if pending.is_error:
            raise HTTPException(503, "Could not verify your reset request. Try again.")
        records = pending.json()
        record = records[0] if records else None
        if not record or (record["completed_at"] is None
                          and datetime.fromisoformat(record["expires_at"]) <= datetime.now(timezone.utc)):
            raise HTTPException(409, "This reset request expired or was replaced. Close this dialog and start again.")
        if record["completed_at"] is None:
            result = await send(service, "POST", "/rest/v1/rpc/reset_oopsie_data",
                                json={"reset_owner": owner, "confirmation": str(request_id)})
            if result.is_error:
                raise HTTPException(503, "Could not reset your data. Try again.")
            reset_at = datetime.fromisoformat(result.json())
        else:
            reset_at = datetime.fromisoformat(record["completed_at"])
        await remove_feedback(service, owner, reset_at)
