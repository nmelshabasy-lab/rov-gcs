from gcs.vehicle.failsafe import Failsafe
from gcs.vehicle.mavlink_link import motion_to_manual_control

fs = Failsafe(input_timeout=1.0, link_timeout=3.0)


def test_all_fine():
    assert fs.evaluate(10.0, last_input=9.8, last_heartbeat=9.5, controller_lost=False) == set()


def test_input_timeout():
    assert fs.evaluate(10.0, 8.0, 9.5, False) == {"input_timeout"}


def test_link_lost_only_after_first_heartbeat():
    assert fs.evaluate(10.0, 9.9, None, False) == set()          # still waiting for vehicle
    assert fs.evaluate(10.0, 9.9, 5.0, False) == {"link_lost"}


def test_controller_lost_and_combined():
    assert fs.evaluate(10.0, 9.9, 9.9, True) == {"controller_lost"}
    assert fs.evaluate(10.0, 1.0, 1.0, True) == {"input_timeout", "link_lost", "controller_lost"}


def test_manual_control_scaling():
    assert motion_to_manual_control({"surge": 0, "sway": 0, "heave": 0, "yaw": 0}) == (0, 0, 500, 0)
    assert motion_to_manual_control({"surge": 1, "sway": -1, "heave": 1, "yaw": 0.5}) == (
        1000, -1000, 1000, 500)
    assert motion_to_manual_control({"surge": 5, "sway": 0, "heave": -5, "yaw": 0}) == (
        1000, 0, 0, 0)
