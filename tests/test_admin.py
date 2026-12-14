import threading

import pytest

from gcs.admin.client import AdminClient
from gcs.admin.server import AdminServer


@pytest.fixture()
def server():
    srv = AdminServer(("127.0.0.1", 0), token="secret", services=["bridge", "camera"],
                      dry_run=True)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def client(srv, token="secret"):
    return AdminClient("127.0.0.1", srv.server_address[1], token, timeout=2.0)


def test_status(server):
    resp = client(server).request("status")
    assert resp["ok"] and resp["result"]["dry_run"] is True
    assert set(resp["result"]["services"]) == {"bridge", "camera"}


def test_bad_token_rejected(server):
    assert client(server, "wrong").request("status") == {"ok": False, "error": "bad token"}


def test_whitelisted_service_restart_dry_run(server):
    resp = client(server).request("restart_service", service="bridge")
    assert resp["ok"] and "dry-run" in resp["result"]


def test_non_whitelisted_service_refused(server):
    resp = client(server).request("restart_service", service="ssh")
    assert not resp["ok"] and "whitelisted" in resp["error"]


def test_power_commands_are_dry_run(server):
    assert "dry-run" in client(server).request("reboot")["result"]
    assert "dry-run" in client(server).request("power_off")["result"]


def test_unknown_command(server):
    assert not client(server).request("format_disk")["ok"]


def test_client_reports_unreachable_server():
    resp = AdminClient("127.0.0.1", 1, "x", timeout=0.5).request("status")
    assert not resp["ok"] and "admin link failed" in resp["error"]
