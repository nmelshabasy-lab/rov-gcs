from gcs.mnflty import protocol as p


def test_crc8_known_answer():
    assert p.crc8(b"123456789") == 0xF4


def test_encode_layout():
    raw = p.encode(p.T_HEARTBEAT, 5)
    assert raw[0] == p.SOF and raw[1] == 2 and raw[2] == p.T_HEARTBEAT and raw[3] == 5
    assert raw[4] == p.crc8(raw[1:4]) and len(raw) == 5


def test_roundtrip_action():
    frame = p.action_frame(9, "pump_b", "speed", 128)
    [back] = p.FrameParser().feed(p.encode_frame(frame))
    assert back == frame
    assert back.args == bytes([4, p.A_SET_SPEED, 128])


def test_parser_handles_split_and_multiple_frames():
    a, b = p.encode(p.T_HEARTBEAT, 1), p.encode(p.T_STOP_ALL, 2)
    parser = p.FrameParser()
    out = parser.feed((a + b)[:3]) + parser.feed((a + b)[3:])
    assert [f.type for f in out] == [p.T_HEARTBEAT, p.T_STOP_ALL]


def test_parser_resyncs_after_garbage():
    parser = p.FrameParser()
    out = parser.feed(b"\x00\xA5\x13junk" + p.encode(p.T_HEARTBEAT, 3))
    assert [f.seq for f in out] == [3]


def test_bad_crc_is_counted_and_dropped():
    raw = bytearray(p.encode(p.T_HEARTBEAT, 4))
    raw[-1] ^= 0xFF
    parser = p.FrameParser()
    assert parser.feed(bytes(raw)) == []
    assert parser.bad_crc == 1
    assert [f.seq for f in parser.feed(p.encode(p.T_HEARTBEAT, 5))] == [5]


def test_bad_length_is_counted():
    parser = p.FrameParser()
    assert parser.feed(bytes([p.SOF, 1, 0])) == []
    assert parser.bad_length >= 1


def test_body_too_long_rejected():
    import pytest
    with pytest.raises(ValueError):
        p.encode(p.T_ACTION, 1, bytes(20))


def test_describe_is_readable():
    text = p.describe(p.action_frame(3, "gripper_a", "close"))
    assert "gripper_a" in text and "close" in text
    assert "bad parameter" in p.describe(p.nack(1, p.T_ACTION, p.E_BAD_PARAM))
