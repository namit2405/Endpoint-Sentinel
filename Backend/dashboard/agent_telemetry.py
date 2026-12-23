import hashlib
import json
import logging
from datetime import datetime, timezone as utc_timezone
from math import isfinite
from ipaddress import ip_address
from secrets import compare_digest

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .health import (
    TELEMETRY_MAX_AGE, WINDOWS_SECURITY_MAX_AGE, WINDOWS_SECURITY_VALUES,
    current_health, observed_at, remember_complete_health,
)
from .public_egress import clean_public_egress
from .models import EndpointDevice, EndpointMetricsHistory, EndpointStatus, LicenseDeviceRecord
from .presence import ONLINE_AGE
from .services.power import normalize_mac
from .windows_updates import record_core_telemetry


logger = logging.getLogger(__name__)
PERCENT_FIELDS = ("cpu_percent", "memory_percent", "disk_percent")
SECURITY_FIELDS = ("firewall_active", "antivirus_active")
HISTORY_FIELDS = PERCENT_FIELDS + ("uptime_seconds",) + SECURITY_FIELDS
PRODUCT_FIELDS = ("firewall_products", "antivirus_products")
LIST_FIELDS = PRODUCT_FIELDS + ("running_apps", "disk_details", "installed_apps")
HEALTH_FIELDS = set(HISTORY_FIELDS + PRODUCT_FIELDS + (
    "process_count", "running_apps", "disk_details", "user_sessions", "network",
)) | WINDOWS_SECURITY_MAX_AGE.keys()
PRESENCE_EPOCH = datetime(1970, 1, 1, tzinfo=utc_timezone.utc)


class TelemetryValidationError(ValueError):
    """A validation error with a fixed, safe-to-log message."""


def token_digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def bearer_token(request):
    header = request.headers.get("Authorization", "")
    return header[7:] if header.startswith("Bearer ") else ""


def legacy_authorized(request):
    token = bearer_token(request)
    key = getattr(settings, "HEARTBEAT_API_KEY", "")
    return bool(token and key and compare_digest(token_digest(token), token_digest(key)))


def device_authorized(request, device, *, device_only=False):
    if device and device.agent_token_digest:
        token = bearer_token(request)
        if not (device.is_active and token and compare_digest(
            token_digest(token), device.agent_token_digest,
        )):
            return (not device_only and device.is_active
                    and device.agent_enforced_at is None and legacy_authorized(request))
        return LicenseDeviceRecord.objects.filter(
            Q(endpoint_device=device) | matching_mac(normalize_mac(device.mac_address)),
            Q(license__valid_from__lte=timezone.now()) | Q(license__valid_from__isnull=True),
            deactivated_at__isnull=True,
            license__status="active",
            license__expires_at__gte=timezone.now(),
        ).exists()
    return (
        not device_only and (device is None or (device.is_active and device.agent_enforced_at is None))
        and legacy_authorized(request)
    )


def matching_mac(mac):
    return (
        Q(mac_address__iexact=mac)
        | Q(mac_address__iexact=mac.replace(":", "-"))
        | Q(mac_address__iexact=mac.replace(":", ""))
    )


def object_body(request):
    value = json.loads(request.body, parse_constant=reject_constant, parse_float=finite_float)
    if not isinstance(value, dict):
        raise TelemetryValidationError("Expected a JSON object")
    return value


def finite_float(value):
    parsed = float(value)
    if not isfinite(parsed):
        raise TelemetryValidationError("JSON numbers must be finite")
    return parsed


def reject_constant(value):
    raise TelemetryValidationError(f"Invalid JSON constant: {value}")


def read_text(data, name, max_length, *, required=False):
    value = data.get(name, "")
    if not isinstance(value, str) or len(value.strip()) > max_length:
        raise TelemetryValidationError(f"Invalid {name}")
    value = value.strip()
    if required and not value:
        raise TelemetryValidationError(f"{name} is required")
    return value


def read_list(value, name):
    if isinstance(value, str):
        value = json.loads(value, parse_constant=reject_constant, parse_float=finite_float)
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise TelemetryValidationError(f"{name} must be an array of objects")
    if len(value) > 20000:
        raise TelemetryValidationError(f"{name} has too many items")
    return value


def validate_fields(data):
    patch = {}
    for name in PERCENT_FIELDS:
        if name in data:
            value = data[name]
            if value is not None and (
                type(value) not in (int, float) or not 0 <= value <= 100
            ):
                raise TelemetryValidationError(f"Invalid {name}")
            patch[name] = value
    for name, limit in (("uptime_seconds", 2**63 - 1), ("process_count", 2**31 - 1)):
        if name in data:
            value = data[name]
            if value is not None and (type(value) is not int or not 0 <= value <= limit):
                raise TelemetryValidationError(f"Invalid {name}")
            patch[name] = value
    for name in SECURITY_FIELDS + ("wol_enabled", "windows_signatures_current", "windows_system_drive_protected"):
        if name in data:
            value = data[name]
            if value is not None and type(value) is not bool:
                raise TelemetryValidationError(f"Invalid {name}")
            patch[name] = value
    if "windows_patch_age_days" in data:
        value = data["windows_patch_age_days"]
        if value is not None and (type(value) is not int or not 0 <= value <= 36500):
            raise TelemetryValidationError("Invalid windows_patch_age_days")
        patch["windows_patch_age_days"] = value
    for name in LIST_FIELDS:
        if name in data and data[name] is not None:
            patch[name] = read_list(data[name], name)
    for products, active in zip(PRODUCT_FIELDS, SECURITY_FIELDS):
        if patch.get(products) and active not in patch:
            patch[active] = any(item.get("enabled") is True for item in patch[products])
    if "running_apps" in patch and "process_count" not in patch:
        patch["process_count"] = len(patch["running_apps"])
    if "user_sessions" in data:
        value = data["user_sessions"]
        if value is None:
            patch["user_sessions"] = None
        else:
            sessions = read_list(value, "user_sessions")
            if len(sessions) > 512:
                raise TelemetryValidationError("Too many user sessions")
            clean = []
            for session in sessions:
                session_id = session.get("id")
                state = session.get("state")
                kind = session.get("type")
                if (type(session_id) is not int or not 0 <= session_id <= 2**32 - 1
                        or state not in ("active", "disconnected", "other")
                        or kind not in ("console", "rdp", "unknown")):
                    raise TelemetryValidationError("Invalid user session")
                clean.append({
                    "id": session_id, "state": state, "type": kind,
                    "username": read_text(session, "username", 256, required=True),
                })
            patch["user_sessions"] = clean
    if "network" in data:
        value = data["network"]
        if value is not None and not isinstance(value, dict):
            raise TelemetryValidationError("Invalid network")
        if value is not None:
            network = {}
            for name in ("interface", "local_mac", "address", "selection"):
                if value.get(name) is not None:
                    network[name] = read_text(value, name, 256)
            for name in ("bytes_sent", "bytes_received", "link_speed_bps"):
                if name in value:
                    number = value[name]
                    if number is not None and (type(number) is not int or not 0 <= number <= 2**64 - 1):
                        raise TelemetryValidationError(f"Invalid network {name}")
                    network[name] = number
            public_egress = clean_public_egress(value.get("public_egress"))
            if public_egress:
                network["public_egress"] = public_egress
            value = network
        patch["network"] = value
    return patch


def sample_timestamp(value, received_at):
    if value is None:
        return None
    if not isinstance(value, str):
        raise TelemetryValidationError("Invalid timestamp")
    sample = parse_datetime(value)
    if sample is None:
        raise TelemetryValidationError("Invalid timestamp")
    if timezone.is_naive(sample):
        sample = timezone.make_aware(sample)
    # Keep the original timestamp as the replay key.
    if sample > received_at + TELEMETRY_MAX_AGE:
        raise TelemetryValidationError("Sample clock is ahead of the server")
    return sample


def resolve_device(mac, *, lock=False):
    if not mac:
        return None
    devices = EndpointDevice.objects
    if lock:
        devices = devices.select_for_update()
    matches = list(devices.filter(matching_mac(mac))[:2])
    if len(matches) > 1:
        raise TelemetryValidationError("Ambiguous registered MAC identity")
    return matches[0] if matches else None


def ingest(request, *, heartbeat, source_ip=None):
    if not bearer_token(request):
        return JsonResponse({"error": "Unauthorized"}, status=401)
    received_at = timezone.now()
    try:
        data = object_body(request)
        hostname = read_text(data, "hostname", 100, required=True)
        mac_string = read_text(data, "mac_address", 32)
        mac = normalize_mac(mac_string) if mac_string else None
        if not mac and not heartbeat:
            raise TelemetryValidationError("mac_address is required")
        os_name = read_text(data, "os", 100) or read_text(data, "os_type", 100)
        version = read_text(data, "agent_version", 20)
        username = read_text(data, "username", 100)
        if heartbeat and (not os_name or not version):
            raise TelemetryValidationError("os and agent_version are required")
        location = read_text(data, "ip_address", 64)
        if not location and heartbeat and source_ip and data.get("collection_type") != "heartbeat":
            location = source_ip
        location = str(ip_address(location)) if location else None
        kind = data.get("device_type")
        kind = kind if kind in ("physical", "vm", "container") else None
        nested = data.get("health_metrics", {})
        if not isinstance(nested, dict):
            raise TelemetryValidationError("health_metrics must be an object")
        patch = validate_fields({**data, **nested})
        sample = sample_timestamp(data.get("timestamp"), received_at)
        expected_fields = set(patch) & HEALTH_FIELDS
        inventory = "installed_apps" in patch
        collection = data.get("collection_type")
        modern_heartbeat = collection == "heartbeat"
        modern_telemetry = collection == "telemetry"
        # Windows collectors finish independently, so a send can contain only
        # OS or platform metadata while the measurement collectors are running.
        metadata_only = modern_telemetry and (
            bool(os_name or kind) or patch.get("wol_enabled") is not None
        )
        if not heartbeat and not expected_fields and not inventory and not metadata_only:
            raise TelemetryValidationError("No telemetry fields")
        inventory_only = inventory and not heartbeat and not expected_fields
        if (modern_heartbeat or modern_telemetry or collection == "inventory") and sample is None:
            raise TelemetryValidationError("timestamp is required")
        if modern_heartbeat and received_at - sample > TELEMETRY_MAX_AGE:
            raise TelemetryValidationError("Heartbeat sample is stale")

        with transaction.atomic():
            device = resolve_device(mac, lock=True)
            if not device_authorized(request, device):
                return JsonResponse({"error": "Unauthorized"}, status=401)
            if (modern_heartbeat or modern_telemetry or collection == "inventory") and not device_authorized(request, device, device_only=True):
                return JsonResponse({"error": "Device enrollment required"}, status=401)
            if inventory_only and not device:
                return JsonResponse({"error": "Endpoint heartbeat required"}, status=404)

            identities = EndpointStatus.objects.select_for_update()
            endpoint = None
            if mac:
                matches = list(identities.filter(
                    matching_mac(mac) | Q(endpoint_device=device)
                    if device else matching_mac(mac)
                )[:2])
                if len(matches) > 1:
                    raise TelemetryValidationError("Ambiguous endpoint MAC identity")
                if matches:
                    endpoint = matches[0]
                if device is None and not inventory_only:
                    device, _ = EndpointDevice.objects.get_or_create(
                        mac_address=endpoint.mac_address if endpoint and endpoint.mac_address else mac,
                        defaults={"hostname": hostname, "os": os_name or "unknown",
                                  "ip_address": location, "device_type": kind or "physical"},
                    )
                    EndpointDevice.objects.select_for_update().get(pk=device.pk)
                    if endpoint is None:
                        endpoint = identities.filter(endpoint_device=device).first()
            else:
                matches = list(identities.filter(hostname=hostname, mac_address__isnull=True)[:2])
                if len(matches) > 1:
                    raise TelemetryValidationError("Ambiguous legacy endpoint hostname")
                if matches:
                    endpoint = matches[0]

            if endpoint is None:
                endpoint = EndpointStatus(
                    mac_address=device.mac_address if device else None,
                    hostname=hostname, os=(device.os if inventory_only else os_name) or "unknown",
                    last_seen=PRESENCE_EPOCH,
                    health_score=0, health_status="unknown",
                    endpoint_device=device,
                )

            write_fields = set()
            if not inventory_only:
                # Legacy health agents often send a generic OS label alongside the
                # full caption already registered by their heartbeat.
                patch["hostname"] = hostname
                if os_name and (not endpoint.pk or endpoint.os == "unknown" or modern_telemetry
                                or heartbeat and os_name not in ("unknown", "Windows")):
                    patch["os"] = os_name
                if location:
                    patch["ip_address"] = location
                if "username" in data and heartbeat and "user_sessions" not in data:
                    patch["username"] = username
                if heartbeat:
                    patch["agent_version"] = version
                if device:
                    if endpoint.endpoint_device_id is None:
                        patch["endpoint_device"] = device
                    device_fields = {"hostname": hostname}
                    if "os" in patch:
                        device_fields["os"] = os_name
                    if location:
                        device_fields["ip_address"] = location
                    if kind:
                        device_fields["device_type"] = kind
                    EndpointDevice.objects.filter(pk=device.pk).update(**device_fields)
                    if (kind or device.device_type) == "vm":
                        patch["wol_enabled"] = False

            stamp = sample or received_at
            observations = dict(endpoint.telemetry_observed_at or {})
            if endpoint.telemetry_observed_at is None:
                for name in HEALTH_FIELDS - WINDOWS_SECURITY_MAX_AGE.keys():
                    previous = observed_at(endpoint, name)
                    if getattr(endpoint, name) is not None and previous:
                        observations[name] = previous.isoformat()
            observed = set()
            for name in expected_fields:
                previous = observed_at(endpoint, name)
                windows_check = name in WINDOWS_SECURITY_MAX_AGE
                if (patch[name] is None and not windows_check) or (previous and stamp <= previous):
                    patch.pop(name)
                else:
                    observations[name] = stamp.isoformat()
                    observed.add(name)
                    if windows_check:
                        observations.setdefault(WINDOWS_SECURITY_VALUES, {})[name] = patch.pop(name)
            new_health = bool(observed)
            if "user_sessions" in observed:
                active = [session["username"] for session in patch["user_sessions"] if session["state"] == "active"]
                patch["username"] = (username if username in active else active[0])[:100] if active else ""
            if "username" in patch:
                if patch["username"]:
                    observations["last_active_user"] = patch["username"]
                elif endpoint.username:
                    observations.setdefault("last_active_user", endpoint.username)
            history_fields = observed.intersection(HISTORY_FIELDS)
            if new_health and (endpoint.health_sample_at is None or stamp > endpoint.health_sample_at):
                patch["last_health_check"] = received_at
                patch["health_sample_at"] = stamp
            qualifies = bool(history_fields.intersection(PERCENT_FIELDS) and received_at - stamp <= TELEMETRY_MAX_AGE)
            if qualifies and (modern_telemetry or modern_heartbeat) and version:
                observations["validated_at"] = stamp.isoformat()
                observations["validated_version"] = version
            if inventory:
                if sample is None or endpoint.inventory_sample_at is None or sample > endpoint.inventory_sample_at:
                    patch["last_inventory_check"] = received_at
                    if sample is not None:
                        patch["inventory_sample_at"] = sample
                else:
                    patch.pop("installed_apps")

            # Older agents can send only health data. Keep that stream compatible
            # while preventing modern retries and inventory from extending presence.
            prior_presence = observed_at(endpoint, "presence")
            live = (heartbeat and (not modern_heartbeat or not prior_presence or stamp > prior_presence)) or (
                not heartbeat and not modern_telemetry and new_health and received_at - stamp <= TELEMETRY_MAX_AGE
                and not (device and device.agent_enforced_at)
            )
            if live:
                if not endpoint.connection_started_at or received_at - endpoint.last_seen > ONLINE_AGE:
                    patch["connection_started_at"] = received_at
                patch["last_seen"] = max(endpoint.last_seen, received_at)
                if modern_heartbeat:
                    observations["presence"] = stamp.isoformat()
            if new_health or (live and (modern_heartbeat or "username" in patch)):
                patch["telemetry_observed_at"] = observations

            for name, value in patch.items():
                setattr(endpoint, name, value)
                write_fields.add(name)
            if new_health:
                score, endpoint.health_status = current_health(endpoint, received_at)
                endpoint.health_score = score if score is not None else 0
                write_fields.update(("health_score", "health_status"))
            if endpoint.pk is None:
                endpoint.save()
            elif write_fields:
                endpoint.save(update_fields=write_fields | {"updated_at"})
            if history_fields:
                EndpointMetricsHistory.objects.create(
                    endpoint=endpoint, endpoint_device=device,
                    timestamp=sample or received_at,
                    health_status=endpoint.health_status, health_score=endpoint.health_score,
                    **{name: patch.get(name) for name in HISTORY_FIELDS},
                )
            if history_fields or observed.intersection(WINDOWS_SECURITY_MAX_AGE):
                remember_complete_health(endpoint, received_at)
            if qualifies and modern_telemetry and device and "windows" in endpoint.os.lower():
                record_core_telemetry(device, version, stamp, received_at)
        return JsonResponse({"status": "ok", "telemetry_accepted": qualifies})
    except (ValueError, UnicodeError, OverflowError) as exc:
        reason = str(exc) if isinstance(exc, TelemetryValidationError) else type(exc).__name__
        logger.warning("Agent %s rejected: %s", "heartbeat" if heartbeat else "health submission", reason)
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception:
        logger.exception("Agent telemetry transaction failed")
        return JsonResponse({"error": "Could not store endpoint telemetry"}, status=500)
