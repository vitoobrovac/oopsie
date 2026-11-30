import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from main import app


OWNER = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
PHOTO = "33333333-3333-4333-8333-333333333333.jpg"
NOW = datetime.now(timezone.utc)
ENV = {"SUPABASE_URL": "https://project.example", "SUPABASE_PUBLISHABLE_KEY": "test-public",
       "SUPABASE_SECRET_KEY": "sb_secret_mock", "SUPABASE_SERVICE_ROLE_KEY": ""}
CONFIRM = "/v1/account/reset/confirm"
REQUEST = "/v1/account/reset/request"


class AccountResetTest(unittest.TestCase):
    def test_reset_requires_a_signed_in_user(self):
        with TestClient(app) as client:
            self.assertEqual(client.post(REQUEST).status_code, 401)
            self.assertEqual(client.post(CONFIRM, json={"request_id": OTHER}).status_code, 401)

    def test_reset_reports_missing_and_malformed_server_keys(self):
        original_client = httpx.AsyncClient

        def supabase(request):
            self.assertEqual(request.url.path, "/auth/v1/user")
            return httpx.Response(200, json={"id": OWNER})

        for key, message in (("", "missing its Supabase server key"),
                             ("sb_secret_••••", "invalid Supabase server key")):
            with self.subTest(message=message):
                with patch.dict(os.environ, {**ENV, "SUPABASE_SECRET_KEY": key}), patch(
                    "main.httpx.AsyncClient", side_effect=lambda **kw: original_client(
                        **kw, transport=httpx.MockTransport(supabase)
                    )
                ), TestClient(app, headers={"Authorization": "Bearer account-session"}) as client:
                    response = client.post(REQUEST)
                self.assertEqual(response.status_code, 503)
                self.assertIn(message, response.json()["detail"])

    def test_reset_requires_owner_confirmation_and_retries_cleanup_safely(self):
        state = {}
        storage_deleted = []
        original_client = httpx.AsyncClient

        def supabase(request):
            self.assertEqual(request.url.host, "project.example")
            path = request.url.path
            payload = json.loads(request.content) if request.content else {}
            if path == "/auth/v1/user":
                owner = OTHER if request.headers["authorization"] == "Bearer other-session" else OWNER
                return httpx.Response(200, json={"id": owner})
            self.assertEqual(request.headers["apikey"], "sb_secret_mock")
            self.assertNotIn("authorization", request.headers)
            if path == "/rest/v1/account_reset_requests":
                if request.method == "POST":
                    self.assertEqual(payload["user_id"], OWNER)
                    self.assertEqual(request.url.params["on_conflict"], "user_id")
                    self.assertIsNone(payload["completed_at"])
                    state.update(payload)
                    return httpx.Response(201)
                belongs_to_owner = request.url.params["user_id"] == f"eq.{OWNER}"
                matching_id = request.url.params["request_id"] == f"eq.{state['request_id']}"
                return httpx.Response(200, json=[state] if belongs_to_owner and matching_id else [])
            if path == "/rest/v1/rpc/reset_oopsie_data":
                self.assertIsNone(state["completed_at"])
                self.assertEqual(payload, {"reset_owner": OWNER, "confirmation": state["request_id"]})
                state["completed_at"] = NOW.isoformat()
                return httpx.Response(200, json=state["completed_at"])
            if path == "/storage/v1/object/list/receipt-scan-feedback":
                self.assertEqual(payload["prefix"], OWNER)
                return httpx.Response(200, json=[
                    {"name": PHOTO, "created_at": NOW.isoformat()},
                    {"name": OTHER + ".png", "created_at": (NOW + timedelta(seconds=1)).isoformat()},
                ])
            self.assertEqual(path, "/storage/v1/object/receipt-scan-feedback")
            self.assertEqual(payload, {"prefixes": [OWNER + "/" + PHOTO]})
            storage_deleted.append(True)
            return httpx.Response(503 if len(storage_deleted) == 1 else 200, json=[])

        with patch.dict(os.environ, ENV), patch("main.httpx.AsyncClient", side_effect=lambda **kw: original_client(
            **kw, transport=httpx.MockTransport(supabase)
        )), TestClient(app, headers={"Authorization": "Bearer account-session"}) as client:
            self.assertEqual(client.post(REQUEST, json={"user_id": OTHER}).status_code, 200)
            expired = {"request_id": state["request_id"]}
            state["expires_at"] = (NOW - timedelta(seconds=1)).isoformat()
            self.assertEqual(client.post(CONFIRM, json=expired).status_code, 409)

            confirmation = client.post(REQUEST).json()
            self.assertEqual(confirmation, {"request_id": state["request_id"]})
            self.assertEqual(client.post(CONFIRM, json=expired).status_code, 409)
            self.assertEqual(client.post(CONFIRM, json=confirmation,
                                         headers={"Authorization": "Bearer other-session"}).status_code, 409)
            self.assertEqual(client.post(CONFIRM, json={**confirmation, "user_id": OTHER}).status_code, 422)
            self.assertIsNone(state["completed_at"])
            self.assertEqual(storage_deleted, [])

            self.assertEqual(client.post(CONFIRM, json=confirmation).status_code, 503)
            self.assertEqual(client.post(CONFIRM, json=confirmation).status_code, 204)
            self.assertEqual(len(storage_deleted), 2)
