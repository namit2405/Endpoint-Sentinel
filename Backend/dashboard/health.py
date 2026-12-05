"""Health scoring for live endpoint telemetry."""

from django.utils.dateparse import parse_datetime

from .presence import OFFLINE_AGE


SCORE_FIELDS = ("cpu_percent", "memory_percent", "disk_percent", "firewall_active", "antivirus_active")


def observed_at(endpoint, name):
    observations = endpoint.telemetry_observed_at or {}
    if name in observations:
        return parse_datetime(observations[name])
    if endpoint.telemetry_observed_at is None and name != "presence":
        return endpoint.health_sample_at or endpoint.last_health_check
    return None


def fresh_value(endpoint, name, at):
    stamp = observed_at(endpoint, name)
    return getattr(endpoint, name) if stamp and at - stamp <= OFFLINE_AGE else None


def current_health(endpoint, at):
    values = [fresh_value(endpoint, name, at) for name in SCORE_FIELDS]
    score, status = calculate_health_score(*values)
    if status == "unknown" and any(getattr(endpoint, name) is not None for name in SCORE_FIELDS):
        return None, "stale"
    return score, status


def calculate_health_score(
    cpu_percent=None,
    memory_percent=None,
    disk_percent=None,
    firewall_active=None,
    antivirus_active=None,
):
    """Return (score, status) for the latest endpoint health measurements."""
    values = (cpu_percent, memory_percent, disk_percent, firewall_active, antivirus_active)
    if all(value is None for value in values):
        return None, "unknown"
    deductions = 0

    for value in (cpu_percent, memory_percent):
        if value is not None:
            if value >= 95:
                deductions += 30
            elif value >= 85:
                deductions += 20
            elif value >= 75:
                deductions += 10

    if disk_percent is not None:
        if disk_percent >= 95:
            deductions += 25
        elif disk_percent >= 85:
            deductions += 15
        elif disk_percent >= 75:
            deductions += 5

    if firewall_active is False:
        deductions += 15
    if antivirus_active is False:
        deductions += 15

    score = max(0, 100 - deductions)
    status = ("critical" if score < 50 else "warning" if score < 75
              else "incomplete" if any(value is None for value in values) else "healthy")
    if status == "incomplete":
        return None, status
    return score, status
