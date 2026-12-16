from gcs.mnflty import protocol as p
from gcs.mnflty.mcu_sim import GRIP_CLOSE_DEG, McuSimulator


def send(mcu, frame, now=0.0):
    [reply] = mcu.feed(p.encode_frame(frame), now)
    return reply


def test_gripper_and_pump_actions():
    mcu = McuSimulator()
    assert send(mcu, p.action_frame(1, "gripper_a", "close")).type == p.T_ACK
    assert mcu.grip[0] == GRIP_CLOSE_DEG
    assert send(mcu, p.action_frame(2, "pump_b", "on")).type == p.T_ACK
    assert mcu.pump[1] == 255
    send(mcu, p.action_frame(3, "pump_b", "speed", 100))
    assert mcu.pump[1] == 100


def test_errors():
    mcu = McuSimulator()
    assert send(mcu, p.Frame(p.T_ACTION, 1, bytes([9, 1, 0]))).args[1] == p.E_UNKNOWN_PAYLOAD
    assert send(mcu, p.Frame(p.T_ACTION, 2, bytes([1, 0x55, 0]))).args[1] == p.E_UNKNOWN_ACTION
    assert send(mcu, p.action_frame(3, "pump_a", "open")).args[1] == p.E_WRONG_PAYLOAD_KIND
    assert send(mcu, p.action_frame(4, "gripper_a", "position", 181)).args[1] == p.E_BAD_PARAM
    assert send(mcu, p.Frame(p.T_ACTION, 5, b"\x01")).args[1] == p.E_BAD_LENGTH
    assert send(mcu, p.Frame(0x7F, 6)).args[1] == p.E_UNKNOWN_TYPE


def test_reply_echoes_sequence_number():
    assert send(McuSimulator(), p.Frame(p.T_HEARTBEAT, 77)).seq == 77


def test_corrupt_frame_gets_nack_with_seq_zero():
    raw = bytearray(p.encode(p.T_HEARTBEAT, 1))
    raw[-1] ^= 0xFF
    [reply] = McuSimulator().feed(bytes(raw), 0.0)
    assert reply.type == p.T_NACK and reply.seq == 0 and reply.args[1] == p.E_BAD_CRC


def test_stop_all_turns_pumps_off():
    mcu = McuSimulator()
    send(mcu, p.action_frame(1, "pump_a", "on"))
    send(mcu, p.Frame(p.T_STOP_ALL, 2))
    assert mcu.pump == [0, 0]


def test_watchdog_switches_pumps_off_and_is_reported_once():
    mcu = McuSimulator()
    send(mcu, p.action_frame(1, "pump_a", "on"), now=0.0)
    mcu.tick(1.0)
    assert mcu.pump[0] == 255            # still within 2 s
    mcu.tick(2.5)
    assert mcu.pump == [0, 0] and mcu.watchdog_tripped
    status = send(mcu, p.Frame(p.T_STATUS_REQ, 2), now=2.6)
    assert status.args[4] & p.FLAG_WATCHDOG
    assert not send(mcu, p.Frame(p.T_STATUS_REQ, 3), now=2.7).args[4] & p.FLAG_WATCHDOG
