import socket

import pytest

pytest.importorskip("serial")

from gcs.mnflty import protocol as p
from gcs.mnflty.bridge import Bridge
from gcs.mnflty.mcu_sim import McuServer
from helpers import wait_for


def bridge_cfg(serial_port):
    return {"host": "127.0.0.1", "port": 0, "serial_port": serial_port, "baud": 115200,
            "settle_s": 0.0, "retry_min_s": 0.1, "retry_max_s": 0.3, "traffic_log": "x"}


class Tcp:
    """Tiny test client speaking raw frames to the bridge."""

    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=2)
        self.sock.settimeout(2)
        self.parser = p.FrameParser()

    def ask(self, frame):
        self.sock.sendall(p.encode_frame(frame))
        while True:
            data = self.sock.recv(256)
            frames = self.parser.feed(data)
            if frames:
                return frames[0]

    def close(self):
        self.sock.close()


@pytest.fixture()
def setup():
    mcu = McuServer(0)
    mcu.start()
    bridge = Bridge(bridge_cfg(f"socket://127.0.0.1:{mcu.port}"))
    bridge.start()
    wait_for(lambda: bridge.serial_ok)
    yield bridge, mcu
    bridge.stop()
    mcu.stop()


def test_command_reaches_mcu_and_reply_returns(setup):
    bridge, mcu = setup
    client = Tcp(bridge.port)
    reply = client.ask(p.action_frame(42, "gripper_b", "close"))
    assert reply.type == p.T_ACK and reply.seq == 42      # original sequence number restored
    assert mcu.mcu.grip[1] == 150
    client.close()


def test_two_clients_get_their_own_replies(setup):
    bridge, _ = setup
    a, b = Tcp(bridge.port), Tcp(bridge.port)
    # both use seq 7 on purpose: the bridge must not mix them up
    ra = a.ask(p.action_frame(7, "pump_a", "on"))
    rb = b.ask(p.action_frame(7, "pump_a", "off"))
    assert ra.type == p.T_ACK and rb.type == p.T_ACK
    rb2 = b.ask(p.Frame(p.T_STATUS_REQ, 7))
    assert rb2.type == p.T_STATUS and rb2.args[2] == 0     # pump_a is off (b turned it off)
    a.close()
    b.close()


def test_error_from_mcu_is_forwarded(setup):
    bridge, _ = setup
    client = Tcp(bridge.port)
    reply = client.ask(p.action_frame(1, "pump_a", "open"))
    assert reply.type == p.T_NACK and reply.args[1] == p.E_WRONG_PAYLOAD_KIND
    client.close()


def test_serial_down_gives_nack_and_serial_reconnects(setup):
    bridge, mcu = setup
    port = mcu.port
    mcu.stop()                                    # "unplug the Arduino"
    wait_for(lambda: not bridge.serial_ok)
    client = Tcp(bridge.port)
    reply = client.ask(p.Frame(p.T_HEARTBEAT, 3))
    assert reply.type == p.T_NACK and reply.args[1] == p.E_BRIDGE_SERIAL_DOWN
    new_mcu = McuServer(port)                     # "plug it back in"
    new_mcu.start()
    try:
        wait_for(lambda: bridge.serial_ok)
        assert client.ask(p.Frame(p.T_HEARTBEAT, 4)).type == p.T_ACK
    finally:
        client.close()
        new_mcu.stop()


def test_garbage_from_client_does_not_break_bridge(setup):
    bridge, _ = setup
    client = Tcp(bridge.port)
    client.sock.sendall(b"\x00\xff\xa5\x01\x00garbage")
    assert client.ask(p.Frame(p.T_HEARTBEAT, 9)).type == p.T_ACK
    client.close()
