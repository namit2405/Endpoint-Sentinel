"""Health scoring for live endpoint telemetry."""

from datetime import timedelta

from django.db.models import Avg, F, Q
from django.utils.dateparse import parse_datetime

SCORE_FIELDS = ("cpu_percent", "memory_percent", "disk_percent", "firewall_active", "antivirus_active")
TELEMETRY_MAX_AGE = timedelta(minutes=2)
AUDIT_MAX_AGE = timedelta(hours=48)
LAST_COMPLETE_HEALTH = "last_complete_health_v1"
DASHBOARD_FIELDS = ("cpu_percent", "memory_percent", "disk_percent", "uptime_seconds")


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


def assess_health(endpoint, at, audit, averages=None):
    """Evaluate the four dashboard health inputs and explain every deduction."""
    averages = averages or {}

    def reading(name):
        stamp = observed_at(endpoint, name)
        if stamp and (endpoint.connection_started_at is None or stamp >= endpoint.connection_started_at):
            return fresh_value(endpoint, name, at)
        return None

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
    audit_valid = audit is not None and timedelta(0) <= at - audit.report_date <= AUDIT_MAX_AGE
    security = audit.risk_score if audit_valid else None
    values = {
        "cpu_percent": averages["cpu"] if cpu is not None and averages.get("cpu") is not None else cpu,
        "memory_percent": averages["ram"] if ram is not None and averages.get("ram") is not None else ram,
        "disk_percent": disk, "security_score": security,
    }
    reasons = [label for value, label in (
        (cpu, "Fresh CPU reading"), (ram, "Fresh RAM reading"), (disk, "Fresh disk reading"),
        (firewall, "Fresh firewall status"), (antivirus, "Fresh antivirus status"),
    ) if value is None]
    if not audit_valid:
        reasons.append("Security audit older than 48 hours" if audit and audit.report_date <= at
                       else "No valid security audit")
    result = {
        **values, "score": None, "status": "incomplete", "evaluated_at": at.isoformat(),
        "audit_at": audit.report_date.isoformat() if audit else None, "disk_drive": drive_name,
        "deductions": [], "missing": reasons, "caps": [],
        "cpu_averaged": cpu is not None and averages.get("cpu") is not None,
        "memory_averaged": ram is not None and averages.get("ram") is not None,
    }
    if reasons:
        return result

    rules = (
        ("CPU usage", values["cpu_percent"], ((95, 30), (85, 20), (75, 10))),
        ("RAM usage", values["memory_percent"], ((95, 30), (85, 20), (75, 10))),
        ("Disk usage", disk, ((95, 25), (90, 20), (85, 15), (80, 10), (75, 5))),
    )
    for label, value, thresholds in rules:
        points = next((points for threshold, points in thresholds if value >= threshold), 0)
        if points:
            result["deductions"].append({"reason": label, "points": points})
    score = max(0, min(100, security) - sum(item["points"] for item in result["deductions"]))
    for limit, reason in (
        (74, "Firewall or antivirus is off" if not (firewall and antivirus) else None),
        (49, "Disk usage reached 95%" if disk >= 95 else None),
    ):
        if reason:
            result["caps"].append({"reason": reason, "limit": limit, "points": max(0, score - limit)})
            score = min(score, limit)
    result.update(score=score, status="critical" if score < 50 else "warning" if score < 75 else "healthy")
    return result


def remember_complete_health(endpoint, at):
    from .models import EndpointReport

    if not endpoint.endpoint_device_id:
        return
    audit = EndpointReport.objects.filter(
        endpoint_device_id=endpoint.endpoint_device_id, report_date__range=(at - AUDIT_MAX_AGE, at),
    ).order_by("-report_date", "-pk").first()
    if audit is None:
        return
    result = assess_health(endpoint, at, audit, utilization_averages([endpoint.pk], at).get(endpoint.pk))
    if result["score"] is not None:
        endpoint.telemetry_observed_at[LAST_COMPLETE_HEALTH] = result
        endpoint.save(update_fields=["telemetry_observed_at"])


def observed_at(endpoint, name):
    observations = endpoint.telemetry_observed_at or {}
    if name in observations:
        return parse_datetime(observations[name])
    if endpoint.telemetry_observed_at is None and name != "presence":
        return endpoint.health_sample_at or endpoint.last_health_check
    return None


def fresh_value(endpoint, name, at):
    stamp = observed_at(endpoint, name)
    return getattr(endpoint, name) if stamp and at - stamp <= TELEMETRY_MAX_AGE else None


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
    if any(value is None for value in values):
        return None, "incomplete"
    deductions = 0

    for value in (cpu_percent, memory_percent):
        if value >= 95:
            deductions += 30
        elif value >= 85:
            deductions += 20
        elif value >= 75:
            deductions += 10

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
    if disk_percent >= 95 or not (firewall_active and antivirus_active):
        score = min(score, 74)
    status = "critical" if score < 50 else "warning" if score < 75 else "healthy"
    return score, status
