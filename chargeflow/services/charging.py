import math


def energy_required(battery_kwh, current_percent, target_percent):
    values = (battery_kwh, current_percent, target_percent)
    if (
        not all(math.isfinite(float(value)) for value in values)
        or battery_kwh <= 0
        or not 0 <= current_percent < target_percent <= 100
    ):
        raise ValueError("Invalid battery or charge percentages")
    return battery_kwh * (target_percent - current_percent) / 100.0


def estimate_hours(energy_kwh, vehicle_power_kw, port_power_kw):
    if not all(
        math.isfinite(float(value))
        for value in (energy_kwh, vehicle_power_kw, port_power_kw)
    ):
        raise ValueError("Charging values must be finite numbers")
    power = min(vehicle_power_kw, port_power_kw)
    if energy_kwh < 0 or power <= 0:
        raise ValueError("Invalid charging values")
    return energy_kwh / power
