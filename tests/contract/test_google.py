"""Checks the app and the fakes against the API descriptions Google publishes."""

import json
import re
from collections.abc import AsyncIterator, Mapping
from typing import Any

import httpx2
import pytest
from cryptography.x509 import load_pem_x509_certificate

from email_labeler.gmail import GmailClient, NotFoundError
from email_labeler.pubsub import CERTS_URL
from tests.fake_gmail import FakeGmail
from tests.fake_google import push

pytestmark = pytest.mark.anyio

DISCOVERY = "https://{api}.googleapis.com/$discovery/rest?version=v1"
JSON_TYPES: Mapping[str, type | tuple[type, ...]] = {
    "string": str,
    "boolean": bool,
    "integer": int,
    "number": (int, float),
    "array": list,
    "object": dict,
}

type Description = Mapping[str, Any]


def describe(api: str) -> Description:
    response = httpx2.get(DISCOVERY.format(api=api), timeout=30)
    return dict(response.raise_for_status().json())


@pytest.fixture(scope="module")
def gmail_api() -> Description:
    return describe("gmail")


def check(value: object, schema: Description, schemas: Description, where: str) -> None:
    """Fail when a value has a field or type that the schema does not allow."""
    if "$ref" in schema:
        schema = schemas[schema["$ref"]]
    assert isinstance(value, JSON_TYPES[schema["type"]]), f"{where} is not a {schema['type']}"
    if "enum" in schema:
        assert value in schema["enum"], f"{where} has the unknown value {value}"
    if isinstance(value, dict):
        for name, item in value.items():
            assert name in schema["properties"], f"{where} has no field {name}"
            check(item, schema["properties"][name], schemas, f"{where}.{name}")
    if isinstance(value, list):
        for item in value:
            check(item, schema["items"], schemas, f"{where}[]")


class CheckedGmail:
    """Passes calls to the fake and compares both directions with Google's description."""

    def __init__(self, gmail: FakeGmail, api: Description) -> None:
        self._gmail = gmail
        self._schemas = api["schemas"]
        self._parameters = api["parameters"]
        self._methods = list(_methods(api))
        self.called: set[str] = set()

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        response = self._gmail(request)
        if request.url.host != "gmail.googleapis.com":
            return response

        method = self._method(request)
        name = method["id"]
        self.called.add(name)
        known = method["parameters"] | self._parameters
        for parameter, value in request.url.params.multi_items():
            assert parameter in known, f"{name} has no parameter {parameter}"
            if "enum" in known[parameter]:
                assert value in known[parameter]["enum"]
            if known[parameter].get("format") == "uint32":
                assert int(value) >= 0
        if request.content:
            body = json.loads(request.content)
            check(body, method["request"], self._schemas, name)
            for field, schema in self._schemas[method["request"]["$ref"]]["properties"].items():
                if name in schema.get("annotations", {}).get("required", ()):
                    assert field in body, f"{name} needs {field}"
        if response.is_success:
            check(response.json(), method["response"], self._schemas, name)
        return response

    def _method(self, request: httpx2.Request) -> Description:
        for method in self._methods:
            pattern = re.sub(r"\{\w+\}", "[^/]+", method["path"])
            if method["httpMethod"] == request.method and re.fullmatch(
                pattern, request.url.path.lstrip("/")
            ):
                return method
        raise AssertionError(f"Google has no {request.method} {request.url.path}")


def _methods(resource: Description) -> list[Description]:
    methods = list(resource.get("methods", {}).values())
    for child in resource.get("resources", {}).values():
        methods.extend(_methods(child))
    return methods


@pytest.fixture
def gmail() -> FakeGmail:
    return FakeGmail()


@pytest.fixture
def google(gmail: FakeGmail, gmail_api: Description) -> CheckedGmail:
    return CheckedGmail(gmail, gmail_api)


@pytest.fixture
async def client(google: CheckedGmail) -> AsyncIterator[GmailClient]:
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(google)) as http:
        yield GmailClient(
            http,
            client_id="client-id",
            client_secret="client-secret",
            refresh_token="refresh-token",
            retry_delay=0,
        )


async def test_every_gmail_call_matches_googles_description(
    client: GmailClient, google: CheckedGmail, gmail: FakeGmail
) -> None:
    for number in range(5):
        gmail.receive(f"m{number}", "a@news.com")

    await client.profile()
    await client.watch("projects/demo/topics/gmail")
    assert len((await client.new_mail(100)).message_ids) == 5
    assert len(await client.search("in:inbox newer_than:7d")) == 5
    assert await client.sender("m0") == "a@news.com"
    await client.organize("m0", labels=["News"], archive=True)
    gmail.oldest_history_id = 200
    with pytest.raises(NotFoundError):
        await client.new_mail(100)

    assert google.called == {
        "gmail.users.getProfile",
        "gmail.users.watch",
        "gmail.users.history.list",
        "gmail.users.messages.list",
        "gmail.users.messages.get",
        "gmail.users.messages.modify",
        "gmail.users.labels.list",
        "gmail.users.labels.create",
    }


def test_one_scope_allows_every_call(gmail_api: Description) -> None:
    """The refresh token only has gmail.modify."""
    needed = ("getProfile", "watch", "list", "get", "modify", "create")
    used = {"users", "history", "messages", "labels"}
    for method in _methods(gmail_api):
        *_, resource, name = method["id"].split(".")
        if resource in used and name in needed:
            assert "https://www.googleapis.com/auth/gmail.modify" in method["scopes"], method["id"]


def test_pushed_messages_match_googles_description() -> None:
    schemas = describe("pubsub")["schemas"]

    check(push({})["message"], schemas["PubsubMessage"], schemas, "message")


def test_google_publishes_its_signing_certificates() -> None:
    certificates = httpx2.get(CERTS_URL, timeout=30).raise_for_status().json()

    assert certificates
    for certificate in certificates.values():
        load_pem_x509_certificate(certificate.encode())
