from gcs.vehicle.actions import action_to_message


def test_payload_action_message():
    assert action_to_message("payload:gripper_a:close") == (
        "payload.command", {"payload": "gripper_a", "action": "close", "param": 0})


def test_payload_action_with_param():
    topic, msg = action_to_message("payload:pump_b:speed:128")
    assert topic == "payload.command" and msg["param"] == 128


def test_stop_all_payloads():
    assert action_to_message("payloads:stop_all") == ("payload.command", {"type": "stop_all"})
