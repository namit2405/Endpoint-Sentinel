"""Validate agent-observed public addresses and enrich fresh readings locally."""
import ipaddress
import re
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import maxminddb
from django.conf import settings
from django.utils.dateparse import parse_datetime

MAX_AGE = timedelta(minutes=30)
DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"


def public_address(value):
    if not isinstance(value, str) or "%" in value:
        return None
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    return address if address.is_global and not address.is_multicast else None


def observed_egress(request):
    try:
        peer = ipaddress.ip_address(request.META.get("REMOTE_ADDR", ""))
        trusted = [ipaddress.ip_network(cidr) for cidr in settings.AGENT_EGRESS_TRUSTED_PROXY_CIDRS]
        if peer.is_loopback:
            # Gunicorn is bound to loopback. Container Nginx overwrites X-Real-IP
            # with the address of its own TCP peer on every API request.
            peer = ipaddress.ip_address(request.META.get("HTTP_X_REAL_IP", ""))
            if peer.is_loopback or not any(peer in network for network in trusted):
                return None
    except ValueError:
        return None

    if any(peer in network for network in trusted):
        # The trusted ingress must replace this header with its observed TCP client.
        return public_address(request.META.get("HTTP_X_AGENT_EGRESS_IP"))
    return public_address(str(peer))


def clean_public_egress(sample, at=None):
    if not isinstance(sample, dict) or not isinstance(sample.get("observed_at"), str):
        return None
    try:
        observed = parse_datetime(sample["observed_at"])
    except ValueError:
        return None
    if not observed or observed.utcoffset() is None:
        return None
    if at is not None and not -timedelta(minutes=2) <= at - observed <= MAX_AGE:
        return None
    result = {"observed_at": observed.isoformat()}
    for family, version in (("ipv4", 4), ("ipv6", 6)):
        record = sample.get(family)
        if not isinstance(record, dict) or not isinstance(record.get("address"), str):
            continue
        address = public_address(record["address"])
        if address is None or address.version != version:
            continue
        ptr = record.get("ptr")
        ptr = ptr.rstrip(".").lower() if isinstance(ptr, str) else None
        if not ptr or len(ptr) > 253 or not re.fullmatch(rf"{DNS_LABEL}(?:[.]{DNS_LABEL})*", ptr):
            ptr = None
        result[family] = {"address": str(address), "ptr": ptr}
    return result if "ipv4" in result or "ipv6" in result else None


@lru_cache(maxsize=512)
def location_for_address(database, modified_ns, address):
    try:
        with maxminddb.open_database(database) as reader:
            record = reader.get(address)
    except (OSError, ValueError, maxminddb.InvalidDatabaseError):
        return None
    if not record:
        return None
    subdivisions = record.get("subdivisions") or []
    city = record.get("city", {}).get("names", {}).get("en")
    region = subdivisions[0].get("names", {}).get("en") if subdivisions else None
    country = record.get("country", {}).get("names", {}).get("en")
    if not (city or region or country):
        return None
    return {"city": city, "region": region, "country": country,
            "accuracy_radius_km": record.get("location", {}).get("accuracy_radius")}


def public_egress_for_dashboard(network, at):
    sample = clean_public_egress((network or {}).get("public_egress"), at)
    database = settings.GEOIP_CITY_DATABASE
    if sample is None or not database:
        return sample
    try:
        modified = Path(database).stat().st_mtime_ns
    except OSError:
        return sample
    for family in ("ipv4", "ipv6"):
        if family in sample:
            record = sample[family]
            record["location"] = location_for_address(database, modified, record["address"])
    return sample
