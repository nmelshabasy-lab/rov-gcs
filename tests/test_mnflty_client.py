import pytest

pytest.importorskip("serial")

from gcs.bus.event_bus import EventBus
from gcs.mnflty.bridge import Bridge
from gcs.mnflty.client import MnfltyClient
from gcs.mnflty.mcu_sim import McuServer
from helpers import get_from, wait_for


def client_cfg(port):
    return {"host": "127.0.0.1", "port": port, "heartbeat_s": 0.2, "timeout_s": 0.6,
            "backoff_min_s": 0.1, "backoff_max_s": 0.4}


def make_bridge(mcu, port=0):
    cfg = {"host": "127.0.0.1", "port": port, "serial_port": f"socket://127.0.0.1:{mcu.port}",
           "baud": 115200, "settle_s": 0.0, "retry_min_s": 0.1, "retry_max_s": 0.3,
           "traffic_log": "x"}
    bridge = Bridge(cfg)
    bridge.start()
    wait_for(lambda: bridge.serial_ok)
    return bridge


def test_client_commands_state_and_reconnect():
    mcu = McuServer(0)
    mcu.start()
    bridge = make_bridge(mcu)
    port = bridge.port
    bus = EventBus()
    states = bus.subscribe_queue("mnflty.state", maxsize=50)
    results = bus.subscribe_queue("payload.result", maxsize=50)
    client = MnfltyClient(bus, client_cfg(port))
    client.start()
    try:
        # connects and heartbeat shows the microcontroller is alive
        get_from(states, match=lambda s: s["state"] == "connected" and s["mcu_ok"] is True)

        # a command is executed and confirmed
        bus.publish("payload.command", {"payload": "gripper_a", "action": "close"})
        res = get_from(results)
        assert res["ok"] and mcu.mcu.grip[0] == 150

        # an invalid command is rejected with a readable reason
        bus.publish("payload.command", {"payload": "pump_a", "action": "open"})
        res = get_from(results)
        assert not res["ok"] and "not valid" in res["error"]
        bus.publish("payload.command", {"payload": "nonsense", "action": "open"})
        assert "invalid command" in get_from(results)["error"]

        # bridge goes away -> disconnected state; commands fail fast
        bridge.stop()
        get_from(states, match=lambda s: s["state"] == "disconnected")
        bus.publish("payload.command", {"payload": "pump_a", "action": "on"})
        assert get_from(results)["error"] in ("not connected", "link lost", "timeout")

        # bridge returns on the same port -> client reconnects by itself
        bridge = make_bridge(mcu, port)
        get_from(states, timeout=8, match=lambda s: s["state"] == "connected")
        bus.publish("payload.command", {"payload": "pump_a", "action": "on"})
        assert get_from(results, match=lambda r: r["ok"])["ok"]
    finally:
        client.stop()
        bridge.stop()
        mcu.stop()


def test_client_reports_mcu_missing():
    mcu = McuServer(0)
    mcu.start()
    bridge = make_bridge(mcu)
    bus = EventBus()
    states = bus.subscribe_queue("mnflty.state", maxsize=50)
    client = MnfltyClient(bus, client_cfg(bridge.port))
    client.start()
    try:
        get_from(states, match=lambda s: s["state"] == "connected" and s["mcu_ok"] is True)
        mcu.stop()
        state = get_from(states, match=lambda s: s["state"] == "connected" and s["mcu_ok"] is False)
        assert "microcontroller" in state["detail"]
    finally:
        client.stop()
        bridge.stop()
