"""C-20261214-16: Phoenix ID down = Wasaly answers 503 PHOENIX_ID_UNAVAILABLE (fail closed)."""
import pytest

from app.services import pid_guard


@pytest.fixture
def pid_down():
    saved = dict(pid_guard.STATE)
    pid_guard.STATE.update(down=True, fails=3, oks=0)
    yield
    pid_guard.STATE.clear()
    pid_guard.STATE.update(saved)


def test_three_fails_down_two_oks_up():
    saved = dict(pid_guard.STATE)
    try:
        pid_guard.STATE.update(down=False, fails=0, oks=0)
        assert pid_guard.record(False, "ConnectError") is None
        assert pid_guard.record(True) is None  # a good check resets the failure streak
        assert [pid_guard.record(False, "x") for _ in range(3)] == [None, None, "down"]
        assert pid_guard.down()
        assert pid_guard.record(True) is None and pid_guard.down()  # one good check is not enough (no flapping)
        assert pid_guard.record(False) is None and pid_guard.down()
        assert [pid_guard.record(True) for _ in range(2)] == [None, "up"]
        assert not pid_guard.down()
    finally:
        pid_guard.STATE.clear()
        pid_guard.STATE.update(saved)


async def test_check_once_fails_on_an_invalid_host():
    ok, err = await pid_guard.check_once("http://phoenix-id.invalid/.well-known/openid-configuration")
    assert ok is False and err


async def test_middleware_blocks_everything_but_health_control_status_and_dictionary(client, pid_down):
    r = await client.get("/api/orders")
    assert r.status_code == 503
    body = r.json()
    assert body == {"detail": pid_guard.MESSAGE, "code": "PHOENIX_ID_UNAVAILABLE", "status": 503, "message": pid_guard.MESSAGE}
    for path in ("/api/auth/login", "/auth/phoenix-id/backchannel-logout", "/api/chat"):
        assert (await client.post(path, json={})).json().get("code") == "PHOENIX_ID_UNAVAILABLE", path
    h = await client.get("/health")
    assert h.status_code == 200 and h.json()["phoenix_id"] == "down"
    assert (await client.get("/health/details")).json()["phoenix_id"]["phoenix_id"] == "down"
    for path in ("/api/public/phoenix-id/status", "/public/phoenix-id/status"):
        s = await client.get(path)
        assert s.status_code == 200 and s.json()["phoenix_id"] == "down" and s.json()["since"], path
    for path in ("/api/app/translations", "/app/translations", "/api/app-config", "/control/v1/health"):
        assert (await client.get(path)).json().get("code") != "PHOENIX_ID_UNAVAILABLE", path


async def test_up_lets_traffic_through(client):
    assert not pid_guard.down()
    assert (await client.get("/health")).json()["phoenix_id"] == "up"
    assert (await client.get("/api/public/phoenix-id/status")).json()["phoenix_id"] == "up"
    assert (await client.get("/api/orders")).status_code != 503  # normal answer, not the fail-closed 503
