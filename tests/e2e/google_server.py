"""Serves the fake Google over HTTPS, plus /control routes with which the tests change it."""

import base64
import gzip
import zlib
from typing import Any

import httpx2
import uvicorn
from fastapi import FastAPI, Request, Response

from tests.fake_gmail import FakeGmail
from tests.fake_google import FakeGoogle, SigningKey

gmail = FakeGmail()
key = SigningKey("current")
google = FakeGoogle(gmail, key)
sentry: list[str] = []

app = FastAPI()


@app.post("/control/token")
def token(claims: dict[str, Any]) -> str:
    return key.token(**claims)


@app.post("/control/receive")
def receive(message_id: str, sender: str, days_old: int = 0) -> None:
    gmail.receive(message_id, sender, days_old=days_old)


@app.post("/control/fail")
def fail(path: str, status: int, times: int) -> None:
    gmail.fail(path, *[status] * times)


@app.post("/control/expire-history")
def expire_history() -> None:
    gmail.oldest_history_id = gmail.history_id


@app.post("/control/credentials")
def credentials(refresh_token: str) -> None:
    gmail.credentials["refresh_token"] = refresh_token
    gmail.access_token = "revoked"


@app.get("/control/state")
def state() -> dict[str, Any]:
    return {
        "labels": {
            message_id: sorted(gmail.labels_of(message_id)) for message_id in gmail.messages
        },
        "calls": gmail.calls,
        "sentry": sentry,
    }


@app.api_route("/{path:path}", methods=["GET", "POST"])
async def answer(request: Request) -> Response:
    body = await request.body()
    if request.headers["Host"] == "sentry.example.com":
        sentry.append(_decode(body, request.headers.get("Content-Encoding")))
        return Response("{}", media_type="application/json")
    url = str(request.url.replace(scheme="https"))
    result = await google(
        httpx2.Request(request.method, url, headers=request.headers.items(), content=body)
    )
    return Response(result.content, result.status_code, media_type="application/json")


def _decode(body: bytes, encoding: str | None) -> str:
    if encoding == "gzip":
        body = gzip.decompress(body)
    elif encoding == "deflate":
        body = zlib.decompress(body)
    try:
        return body.decode()
    except UnicodeDecodeError:
        return base64.b64encode(body).decode()


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=443,
        ssl_certfile="/certificates/server.pem",
        ssl_keyfile="/certificates/server.key",
        log_level="warning",
    )
