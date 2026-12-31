"""Narrow Threads client. No redirects, automatic retries or raw diagnostics."""

from datetime import datetime
from http.client import HTTPSConnection, HTTPException
import json
import os
from urllib.parse import urlencode

from .plan import HANDLE
from .state import Blocked, identifier


class Threads:
    def __init__(self, account, clock):
        self.account = account
        self.clock = clock
        self.token = os.environ.get("THREADS_ACCESS_TOKEN")
        expiry = os.environ.get("THREADS_EXPIRES_AT")
        if not self.token or not expiry:
            raise Blocked("access_missing")
        try:
            self.expires = datetime.fromisoformat(expiry)
            if self.expires.tzinfo is None or not self.token.isascii() or any(
                not 33 <= ord(c) <= 126 for c in self.token
            ):
                raise ValueError
        except ValueError:
            raise Blocked("access_invalid") from None
        self.check_access()

    def check_access(self):
        if self.clock() >= self.expires:
            raise Blocked("access_expired")

    def request(self, path, fields=None, before_send=None):
        self.check_access()
        conn = HTTPSConnection("graph.threads.com", timeout=10)
        headers = {"Authorization": "Bearer " + self.token}
        body = None
        if fields is not None:
            body = urlencode(fields)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            conn.connect()
            self.check_access()
            if before_send:
                before_send()
            conn.request("GET" if body is None else "POST", "/v1.0/" + path, body, headers)
            result = conn.getresponse()
            raw = result.read(65537)
            if result.status in (401, 403):
                raise Blocked("access_rejected")
            if result.status == 429:
                raise Blocked("provider_limit")
            if len(raw) > 65536:
                raise Blocked("invalid_response")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise Blocked("invalid_response")
            error = data.get("error")
            if isinstance(error, dict) and error.get("code") == 190:
                raise Blocked("access_rejected")
            if isinstance(error, dict) and error.get("code") == 200:
                # "API access blocked": Meta locked the developer account or app.
                raise Blocked("access_blocked")
            if result.status != 200 or "error" in data:
                raise Blocked("provider_error")
            return data
        except (HTTPException, OSError, ValueError, RecursionError):
            raise Blocked("request_failed") from None
        finally:
            conn.close()

    def verify(self, before_send):
        me = self.request("me?fields=id,username", before_send=before_send)
        if me.get("id") != self.account or me.get("username") != HANDLE:
            raise Blocked("account_mismatch")

    def create(self, payload, before_send):
        result = self.request(f"{self.account}/threads", payload, before_send)
        container = result.get("id")
        if not identifier(container):
            raise Blocked("invalid_creation_id")
        return container

    def status(self, container, before_send):
        result = self.request(f"{container}?fields=status,error_message", before_send=before_send)
        return result.get("status")

    def publish(self, container, before_send):
        result = self.request(f"{self.account}/threads_publish",
                              {"creation_id": container}, before_send)
        if not identifier(result.get("id")):
            raise Blocked("invalid_publish_id")
        return result["id"]
