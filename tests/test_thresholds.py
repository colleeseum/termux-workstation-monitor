from workstation_monitor.cli import threshold_state


def test_high_value_thresholds() -> None:
    assert threshold_state(50, 80, 90) == "normal"
    assert threshold_state(80, 80, 90) == "warning"
    assert threshold_state(90, 80, 90) == "critical"


def test_low_value_thresholds() -> None:
    assert threshold_state(2048, 1024, 512, low_is_bad=True) == "normal"
    assert threshold_state(1024, 1024, 512, low_is_bad=True) == "warning"
    assert threshold_state(512, 1024, 512, low_is_bad=True) == "critical"
