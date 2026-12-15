from fastapi.testclient import TestClient

from email_labeler.ports import EmailAuthenticationError
from tests.conftest import AUTH, SERVICE_ACCOUNT, FakeValidator, push_body
from tests.fakes import FakeRepository, make_email

NOTIFICATION = {"emailAddress": "user@gmail.com", "historyId": 12345}


def test_valid_payload_processes_message_and_returns_ok(
    client: TestClient, repo: FakeRepository, validator: FakeValidator
) -> None:
    repo.new_message_ids = ["msg1"]
    repo.emails["msg1"] = make_email()
    response = client.post("/labler", json=push_body(NOTIFICATION), headers=AUTH)
    assert response.status_code == 200
    assert ("get_new_message_ids", "12345") in repo.calls
    assert ("apply_label", "msg1", "Newsletters") in repo.calls
    assert validator.calls == [("token", SERVICE_ACCOUNT)]


def test_notification_keys_are_case_insensitive(client: TestClient, repo: FakeRepository) -> None:
    body = push_body({"EmailAddress": "u", "HISTORYID": 7})
    assert client.post("/labler", json=body, headers=AUTH).status_code == 200
    assert ("get_new_message_ids", "7") in repo.calls


def test_invalid_json_in_payload_returns_bad_request(client: TestClient) -> None:
    body = push_body(None, raw_data="bm90LWpzb24=")  # "not-json"
    assert client.post("/labler", json=body, headers=AUTH).status_code == 400


def test_json_null_payload_returns_bad_request(client: TestClient) -> None:
    body = push_body(None, raw_data="bnVsbA==")  # "null"
    assert client.post("/labler", json=body, headers=AUTH).status_code == 400


def test_string_history_id_returns_bad_request(client: TestClient) -> None:
    body = push_body({"emailAddress": "u", "historyId": "123"})
    assert client.post("/labler", json=body, headers=AUTH).status_code == 400


def test_invalid_base64_returns_bad_request(client: TestClient) -> None:
    body = push_body(None, raw_data="!!!not-base64!!!")
    assert client.post("/labler", json=body, headers=AUTH).status_code == 400


def test_malformed_envelope_returns_bad_request(client: TestClient) -> None:
    assert client.post("/labler", content=b"{}", headers=AUTH).status_code == 400


def test_empty_history_returns_ok_with_no_processing(
    client: TestClient, repo: FakeRepository
) -> None:
    assert client.post("/labler", json=push_body(NOTIFICATION), headers=AUTH).status_code == 200
    assert [c[0] for c in repo.calls] == ["get_new_message_ids"]


def test_authentication_failure_returns_service_unavailable(
    client: TestClient, repo: FakeRepository
) -> None:
    repo.fail_on["get_new_message_ids"] = EmailAuthenticationError("rejected")
    assert client.post("/labler", json=push_body(NOTIFICATION), headers=AUTH).status_code == 503


def test_authentication_failure_during_fetch_returns_service_unavailable(
    client: TestClient, repo: FakeRepository
) -> None:
    repo.new_message_ids = ["msg1"]
    repo.fail_on["get_email"] = EmailAuthenticationError("rejected")
    assert client.post("/labler", json=push_body(NOTIFICATION), headers=AUTH).status_code == 503


def test_other_message_failure_is_skipped_and_returns_ok(
    client: TestClient, repo: FakeRepository
) -> None:
    repo.new_message_ids = ["msg1", "msg2"]
    repo.fail_on["get_email"] = RuntimeError("boom")
    assert client.post("/labler", json=push_body(NOTIFICATION), headers=AUTH).status_code == 200
    assert [c for c in repo.calls if c[0] == "get_email"] == [
        ("get_email", "msg1"),
        ("get_email", "msg2"),
    ]


def test_missing_auth_header_returns_unauthorized(client: TestClient) -> None:
    assert client.post("/labler", json=push_body(NOTIFICATION)).status_code == 401


def test_non_bearer_auth_header_returns_unauthorized(client: TestClient) -> None:
    response = client.post(
        "/labler", json=push_body(NOTIFICATION), headers={"Authorization": "Basic x"}
    )
    assert response.status_code == 401


def test_invalid_token_returns_unauthorized(client: TestClient, validator: FakeValidator) -> None:
    validator.valid = False
    assert client.post("/labler", json=push_body(NOTIFICATION), headers=AUTH).status_code == 401
