"""Runs the image against a fake Google in a second container. A numbers refer to the spec."""

import json
from concurrent.futures import ThreadPoolExecutor

from tests.docker import docker, wait_until
from tests.e2e.conftest import Google, Service, StartService
from tests.fake_google import notification, push


def test_a1_matching_mail_is_labeled_and_archived(service: Service, google: Google) -> None:
    service.edit_rules(
        'rules:\n  - match: {from: "@NEWS.com"}\n'
        "    actions: [{type: label, label: News}, {type: archive}]\n"
    )
    google.receive("m1", "Weekly <hi@news.com>")
    google.receive("m2", "Friend <friend@example.com>")

    assert service.notify() == 204

    assert google.labels_of("m1") == {"News", "UNREAD"}
    assert google.labels_of("m2") == {"INBOX", "UNREAD"}


def test_a2_a_short_gmail_failure_is_retried(service: Service, google: Google) -> None:
    google.receive("m1")
    google.control("fail", path="/messages/m1", status=503, times=2)

    assert service.notify() == 204

    assert "News" in google.labels_of("m1")


def test_a3_mail_is_not_lost_when_the_service_stops_during_an_outage(
    start_service: StartService, google: Google
) -> None:
    with start_service() as service:
        assert service.notify() == 204
        google.receive("m1")
        google.receive("m2")
        google.control("fail", path="/messages/m2", status=503, times=3)
        assert service.notify() == 503
        docker("kill", service.container.id)

    with start_service() as service:
        assert service.notify() == 204

    assert "News" in google.labels_of("m1")
    assert "News" in google.labels_of("m2")


def test_a4_simultaneous_notifications_process_mail_once(service: Service, google: Google) -> None:
    google.receive("m1")

    with ThreadPoolExecutor() as pool:
        assert set(pool.map(lambda _: service.notify(), range(5))) == {204}

    assert google.calls().count("POST /messages/m1/modify") == 1


def test_a5_an_expired_position_rescans_the_inbox(service: Service, google: Google) -> None:
    google.receive("eight days", days_old=8)
    google.receive("six days", days_old=6)
    google.control("expire-history")

    assert service.notify() == 204

    assert "News" in google.labels_of("six days")
    assert "News" not in google.labels_of("eight days")
    wait_until(
        lambda: "Rescanned 1 inbox messages from the last 7 days" in google.sentry(),
        service.container,
    )


def test_a6_the_position_survives_a_restart(start_service: StartService, google: Google) -> None:
    with start_service() as service:
        assert service.notify() == 204

    # A first run would only look back one day.
    google.receive("m1", days_old=2)
    with start_service() as service:
        assert service.notify() == 204

    assert "News" in google.labels_of("m1")


def test_a7_a8_unwanted_pushes_do_nothing(service: Service, google: Google) -> None:
    google.receive("m1")
    before = google.calls()

    assert service.http.post("/webhook", json=notification()).status_code == 401
    assert service.notify(aud="https://other.example.com") == 401
    assert service.notify(email="other@demo.iam.gserviceaccount.com") == 401
    assert service.notify(exp=1) == 401
    assert service.notify(notification(email="other@example.com")) == 204
    assert service.notify(push("not JSON")) == 204

    assert google.calls() == before


def test_a9_revoked_credentials_are_reported_and_mail_waits(
    service: Service, google: Google
) -> None:
    google.receive("m1")
    google.control("credentials", refresh_token="another")

    assert service.notify() == 503
    report = service.http.get("/health")
    assert report.status_code == 503
    assert report.json()["checks"]["gmail"]["status"] == "unhealthy"
    wait_until(lambda: "re-mint GMAIL_REFRESH_TOKEN" in google.sentry(), service.container)

    google.control("credentials", refresh_token="refresh-token")
    assert service.notify() == 204
    assert "News" in google.labels_of("m1")


def test_a10_a_broken_rules_edit_keeps_the_last_good_rules(
    service: Service, google: Google
) -> None:
    service.edit_rules("rules:\n  - Match: {from: x}\n")
    google.receive("m1")

    assert service.notify() == 204

    assert "News" in google.labels_of("m1")
    wait_until(lambda: "Keeping the last good rules" in google.sentry(), service.container)


def test_errors_are_attributed_to_our_code_and_release(service: Service, google: Google) -> None:
    google.receive("m1")
    google.control("fail", path="/m1/modify", status=400, times=2)
    assert service.notify() == 204
    wait_until(lambda: "Message m1 cannot be organized" in google.sentry(), service.container)

    lines = google.sentry().splitlines()
    event = next(json.loads(line) for line in lines if "Message m1 cannot be organized" in line)

    frames = event["threads"]["values"][0]["stacktrace"]["frames"]
    assert "email_labeler.processor" in {frame["module"] for frame in frames if frame["in_app"]}
    assert event["release"] == "e2e"


def test_a13_a_failed_watch_renewal_is_reported(
    start_service: StartService, google: Google
) -> None:
    google.control("fail", path="/watch", status=400, times=1)

    with start_service() as service:
        wait_until(lambda: '"status":"error"' in google.sentry(), service.container)
        report = service.http.get("/health")

    assert report.status_code == 503
    assert report.json()["checks"]["watch"]["status"] == "unhealthy"


def test_a14_nothing_personal_leaves_the_service(service: Service, google: Google) -> None:
    google.receive("m1", "Friend <friend@news.com>")
    google.receive("m2", "Friend <friend@news.com>")
    google.control("fail", path="/m2/modify", status=400, times=2)

    assert service.notify() == 204

    wait_until(lambda: "Message m2 cannot be organized" in google.sentry(), service.container)
    logs = service.container.logs()
    assert "Message m1: label (rule 0)" in logs
    for line in logs.splitlines():
        json.loads(line)
    for secret in ("friend", "Secret plans", "owner@", "client-secret", "refresh-token", "eyJ"):
        assert secret not in logs
        assert secret not in google.sentry()


def test_a_healthy_service_reports_its_checks_and_its_watch(
    service: Service, google: Google
) -> None:
    report = service.http.get("/health")

    assert report.status_code == 200
    assert {name: check["status"] for name, check in report.json()["checks"].items()} == {
        "gmail": "healthy",
        "watch": "healthy",
        "processing": "healthy",
    }
    wait_until(lambda: "gmail-watch-renewal" in google.sentry(), service.container)
