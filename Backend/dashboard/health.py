"""Health scoring for live endpoint telemetry."""

from datetime import timedelta

from django.db.models import Avg, F, Q
from django.utils.dateparse import parse_datetime

SCORE_FIELDS = ("cpu_percent", "memory_percent", "disk_percent", "firewall_active", "antivirus_active")
TELEMETRY_MAX_AGE = timedelta(minutes=2)
LAST_COMPLETE_HEALTH = "last_complete_health_v2"
WINDOWS_SECURITY_VALUES = "windows_security_values"
WINDOWS_SECURITY_MAX_AGE = {
    "windows_signatures_current": TELEMETRY_MAX_AGE,
    "windows_patch_age_days": timedelta(minutes=65),
    "windows_system_drive_protected": timedelta(minutes=15),
}
WINDOWS_SECURITY_WEIGHTS = {
    "firewall": 30,
    "antivirus": 30,
    "signatures": 15,
}
DASHBOARD_FIELDS = ("cpu_percent", "memory_percent", "disk_percent", "uptime_seconds")
UTILIZATION_DEDUCTIONS = (("CPU usage", 30), ("RAM usage", 30), ("Disk usage", 25))


def utilization_averages(endpoint_ids, at):
    from .models import EndpointMetricsHistory

    return {
        row["endpoint_id"]: row
        for row in EndpointMetricsHistory.objects.filter(
            endpoint_id__in=endpoint_ids, timestamp__range=(at - TELEMETRY_MAX_AGE, at),
        ).filter(
            Q(endpoint__connection_started_at__isnull=True) | Q(timestamp__gte=F("endpoint__connection_started_at"))
        ).order_by().values("endpoint_id").annotate(cpu=Avg("cpu_percent"), ram=Avg("memory_percent"))
    }


def live_security_score(firewall, antivirus):
    if firewall is None or antivirus is None:
        return None
    return 50 * (int(firewall) + int(antivirus))


def session_reading(endpoint, name, at):
    stamp = observed_at(endpoint, name)
    if stamp and (endpoint.connection_started_at is None or stamp >= endpoint.connection_started_at):
        return fresh_value(endpoint, name, at)
    return None


def assess_security(endpoint, at, firewall, antivirus):
    if "windows" not in endpoint.os.lower():
        return live_security_score(firewall, antivirus), None

    checks = {
        "firewall": firewall,
        "antivirus": antivirus,
        "signatures": session_reading(endpoint, "windows_signatures_current", at),
    }
    return windows_security_assessment(checks)


def windows_security_assessment(checks):
    firewall, antivirus = checks["firewall"], checks["antivirus"]
    score = live_security_score(firewall, antivirus)
    reporting = [name for name, value in checks.items() if value is not None]
    if score is not None:
        weight = sum(WINDOWS_SECURITY_WEIGHTS[name] for name in reporting)
        passed = sum(WINDOWS_SECURITY_WEIGHTS[name] for name in reporting if checks[name])
        score = round(100 * passed / weight)
        if not (firewall and antivirus):
            score = min(score, 74)
    return score, {"reporting": len(reporting), "total": len(checks), "checks": checks}


def assess_health(endpoint, at, averages=None):
    """Score live resource usage and protection status."""
    averages = averages or {}

    def reading(name):
        return session_reading(endpoint, name, at)

    cpu, ram = (reading(name) for name in ("cpu_percent", "memory_percent"))
    disk = reading("disk_percent")
    volumes = (reading("disk_details") or []) if "windows" in endpoint.os.lower() else []
    fixed_drives = [
        (drive["percent"], drive.get("drive", "")) for drive in volumes
        if isinstance(drive, dict) and type(drive.get("percent")) in (int, float) and 0 <= drive["percent"] <= 100
    ]
    drive_name = None
    if fixed_drives:
        disk, drive_name = max(fixed_drives, key=lambda drive: drive[0])
    firewall, antivirus = (reading(name) for name in ("firewall_active", "antivirus_active"))
    security, coverage = assess_security(endpoint, at, firewall, antivirus)
    values = {
        "cpu_percent": averages["cpu"] if cpu is not None and averages.get("cpu") is not None else cpu,
        "memory_percent": averages["ram"] if ram is not None and averages.get("ram") is not None else ram,
        "disk_percent": disk, "security_score": security,
    }
    reasons = [label for value, label in (
        (cpu, "Fresh CPU reading"), (ram, "Fresh RAM reading"), (disk, "Fresh disk reading"),
        (firewall, "Fresh firewall status"), (antivirus, "Fresh antivirus status"),
    ) if value is None]
    result = {
        **values, "score": None, "status": "incomplete", "evaluated_at": at.isoformat(),
        "disk_drive": drive_name,
        "deductions": [], "missing": reasons, "caps": [],
        "cpu_averaged": cpu is not None and averages.get("cpu") is not None,
        "memory_averaged": ram is not None and averages.get("ram") is not None,
    }
    if coverage is not None:
        result["security_coverage"] = coverage
    if reasons:
        return result

    readings = (values["cpu_percent"], values["memory_percent"], disk)
    for (label, points), value in zip(UTILIZATION_DEDUCTIONS, readings):
        if value == 100:
            result["deductions"].append({"reason": label, "points": points})
    return with_health_score(result, security)


def with_health_score(result, security):
    score = max(0, security - sum(item["points"] for item in result["deductions"]))
    return {**result, "score": score, "status": "critical" if score < 50 else "warning" if score < 75 else "healthy"}


def refresh_recorded_windows_health(recorded):
    coverage = recorded.get("security_coverage")
    if not coverage or coverage["checks"].keys() == WINDOWS_SECURITY_WEIGHTS.keys():
        return recorded

    checks = {name: coverage["checks"].get(name) for name in WINDOWS_SECURITY_WEIGHTS}
    security, coverage = windows_security_assessment(checks)
    updated = {**recorded, "security_score": security, "security_coverage": coverage}
    return with_health_score(updated, security) if security is not None and recorded["score"] is not None else updated


def remember_complete_health(endpoint, at):
    result = assess_health(endpoint, at, utilization_averages([endpoint.pk], at).get(endpoint.pk))
    if result["score"] is not None:
        endpoint.telemetry_observed_at.pop("last_complete_health_v1", None)
        endpoint.telemetry_observed_at[LAST_COMPLETE_HEALTH] = result
        endpoint.save(update_fields=["telemetry_observed_at"])


def observed_at(endpoint, name):
    observations = endpoint.telemetry_observed_at or {}
    if name in observations:
        return parse_datetime(observations[name])
    if endpoint.telemetry_observed_at is None and name != "presence" and name not in WINDOWS_SECURITY_MAX_AGE:
        return endpoint.health_sample_at or endpoint.last_health_check
    return None


def fresh_value(endpoint, name, at):
    stamp = observed_at(endpoint, name)
    if name in WINDOWS_SECURITY_MAX_AGE:
        if stamp and at - stamp <= WINDOWS_SECURITY_MAX_AGE[name]:
            return (endpoint.telemetry_observed_at or {}).get(WINDOWS_SECURITY_VALUES, {}).get(name)
        return None
    return getattr(endpoint, name) if stamp and at - stamp <= TELEMETRY_MAX_AGE else None


def current_health(endpoint, at):
    values = [fresh_value(endpoint, name, at) for name in SCORE_FIELDS]
    security, _ = assess_security(endpoint, at, *values[-2:])
    score, status = score_from_readings(values, security)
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
    return score_from_readings(values, live_security_score(firewall_active, antivirus_active))


def score_from_readings(values, security):
    if all(value is None for value in values):
        return None, "unknown"
    if any(value is None for value in values):
        return None, "incomplete"
    deductions = sum(
        points for (_, points), value in zip(UTILIZATION_DEDUCTIONS, values)
        if value == 100
    )

    score = max(0, security - deductions)
    status = "critical" if score < 50 else "warning" if score < 75 else "healthy"
    return score, status
