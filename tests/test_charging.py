import pytest

from chargeflow.services.charging import energy_required, estimate_hours


def test_energy_calculation():
    assert energy_required(80, 25, 75) == 40


def test_charging_power_is_limited_by_vehicle_and_port():
    assert estimate_hours(40, 50, 100) == 0.8


def test_rejects_invalid_target():
    with pytest.raises(ValueError):
        energy_required(60, 90, 70)
    with pytest.raises(ValueError):
        energy_required(60, 70, 70)
    with pytest.raises(ValueError):
        energy_required(float("nan"), 10, 80)
    with pytest.raises(ValueError):
        estimate_hours(float("inf"), 50, 50)
