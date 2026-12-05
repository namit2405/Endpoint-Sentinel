"""
Real-Time Monitoring API Endpoints

Provides current and historical metrics for CPU/memory/disk monitoring.
Supports time-series data aggregation for chart visualization.

Endpoints:
  GET  /api/endpoints/current/              — latest metrics for all endpoints
  GET  /api/endpoints/<hostname>/history/   — historical metrics for one endpoint
  POST /api/endpoints/health-history/       — agents post new metric snapshots
"""

import json
import logging
from datetime import datetime, timedelta, timezone

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.utils.timezone import now
from django.db.models import Avg, Exists, F, OuterRef, Q, Window
from django.db.models.functions import RowNumber
from django.db.models.functions import TruncHour
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import IsAuthenticated

from .models import EndpointStatus, EndpointMetricsHistory
from .health import current_health, fresh_value
from .api_views import _scope_statuses

logger = logging.getLogger(__name__)


@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def current_metrics(request):
    """Get latest CPU/memory/disk metrics for all endpoints.
    
    GET /api/endpoints/current/
    
    Returns:
    {
        "endpoints": [
            {
                "id": 1,
                "hostname": "PC01",
                "mac_address": "AA:BB:CC:DD:EE:FF",
                "presence": "online",
                "cpu_percent": 45.2,
                "memory_percent": 50.0,
                "disk_percent": 50.0,
                "firewall_active": true,
                "antivirus_active": true,
                "health_status": "healthy",
                "health_score": 82.5,
                "last_health_check": "2026-09-01T12:34:56Z",
                "last_seen": "2026-09-01T12:34:56Z"
            }
        ]
    }
    """
    try:
        endpoints = _scope_statuses(request, EndpointStatus.objects.all())
        
        data = {
            "endpoints": [],
            "timestamp": now().isoformat(),
            "count": endpoints.count()
        }
        
        at = now()
        for endpoint in endpoints:
            score, status = current_health(endpoint, at)
            data["endpoints"].append({
                "id": endpoint.id,
                "hostname": endpoint.hostname,
                "mac_address": endpoint.mac_address,
                "presence": endpoint.presence,
                **{name: fresh_value(endpoint, name, at) for name in (
                    "cpu_percent", "memory_percent", "disk_percent", "uptime_seconds",
                    "firewall_active", "antivirus_active",
                )},
                "health_status": status,
                "health_score": score,
                "last_seen": endpoint.last_seen.isoformat() if endpoint.last_seen else None,
                "last_health_check": endpoint.last_health_check.isoformat() if endpoint.last_health_check else None,
            })
        
        return JsonResponse(data)
    
    except Exception as e:
        logger.error(f"Error fetching current metrics: {e}")
        return JsonResponse({"error": "Metrics request failed"}, status=500)


@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def historical_metrics(request, hostname):
    """Get historical metrics for a specific endpoint.
    
    GET /api/endpoints/<hostname>/history/
    
    Query Parameters:
        limit=120      — number of snapshots to return (default: 120)
        interval=60    — aggregate snapshots by N seconds (default: no aggregation)
        hours=24       — fetch data from last N hours (default: 24)
    
    Returns:
    {
        "hostname": "PC01",
        "mac_address": "AA:BB:CC:DD:EE:FF",
        "history": [
            {
                "timestamp": "2026-09-01T12:00:00Z",
                "cpu_percent": 45.2,
                "memory_percent": 50.0,
                "disk_percent": 50.0,
                "health_status": "healthy",
                "health_score": 82.5,
                "firewall_active": true,
                "antivirus_active": true
            }
        ]
    }
    """
    try:
        # Get query parameters
        limit = int(request.GET.get("limit", 120))
        interval = int(request.GET.get("interval", 0))
        hours = int(request.GET.get("hours", 24))
        
        # Validate limits
        limit = min(max(limit, 1), 1000)  # 1-1000 range
        
        # Get endpoint
        try:
            endpoint = _scope_statuses(request, EndpointStatus.objects.all()).get(hostname=hostname)
        except (EndpointStatus.DoesNotExist, EndpointStatus.MultipleObjectsReturned):
            return JsonResponse({"error": f"Endpoint '{hostname}' not found"}, status=404)
        
        # Time range
        cutoff_time = now() - timedelta(hours=hours)
        
        # Query metrics
        metrics = EndpointMetricsHistory.objects.filter(
            endpoint=endpoint,
            timestamp__gte=cutoff_time
        ).order_by('-timestamp')[:limit]
        
        # Build response
        history = []
        for metric in reversed(metrics):
            history.append({
                "timestamp": metric.timestamp.isoformat(),
                "cpu_percent": metric.cpu_percent,
                "memory_percent": metric.memory_percent,
                "disk_percent": metric.disk_percent,
                "uptime_seconds": metric.uptime_seconds,
                "health_status": metric.health_status,
                "health_score": metric.health_score,
                "firewall_active": metric.firewall_active,
                "antivirus_active": metric.antivirus_active,
            })
        
        return JsonResponse({
            "hostname": endpoint.hostname,
            "mac_address": endpoint.mac_address,
            "history": history,
            "count": len(history),
            "timestamp": now().isoformat()
        })
    
    except Exception as e:
        logger.error(f"Error fetching historical metrics for {hostname}: {e}")
        return JsonResponse({"error": "Metrics request failed"}, status=500)


@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def health_history(request):
    """Get historical metrics for all endpoints or filtered set.
    
    GET /api/endpoints/health-history/
    
    Query Parameters:
        limit=120      — snapshots per endpoint (default: 120)
        interval=60    — aggregate by N seconds (default: no aggregation)
        hours=24       — fetch from last N hours (default: 24)
        mac_address=   — filter by MAC address (optional)
        health=        — filter by health_status (healthy|warning|critical, optional)
    
    Returns:
    {
        "endpoints": [
            {
                "hostname": "PC01",
                "mac_address": "AA:BB:CC:DD:EE:FF",
                "presence": "online",
                "health_status": "healthy",
                "history": [
                    {
                        "timestamp": "2026-09-01T12:00:00Z",
                        "cpu_percent": 45.2,
                        "memory_percent": 50.0,
                        "disk_percent": 50.0,
                        "health_status": "healthy",
                        "health_score": 82.5
                    }
                ]
            }
        ],
        "timestamp": "2026-09-01T12:34:56Z"
    }
    """
    try:
        try:
            limit = min(max(int(request.GET.get("limit", 120)), 1), 1000)
            interval = int(request.GET.get("interval", 0))
            hours = min(max(int(request.GET.get("hours", 24)), 1), 168)
        except ValueError:
            return JsonResponse({"error": "Invalid metrics time range"}, status=400)
        health_filter = request.GET.get("health", "")
        cutoff = now() - timedelta(hours=hours)
        recent = EndpointMetricsHistory.objects.filter(timestamp__gte=cutoff).filter(
            Q(cpu_percent__isnull=False) | Q(memory_percent__isnull=False) | Q(disk_percent__isnull=False)
            | Q(uptime_seconds__isnull=False) | Q(firewall_active__isnull=False) | Q(antivirus_active__isnull=False)
        )
        endpoints = _scope_statuses(request, EndpointStatus.objects.filter(
            Exists(recent.filter(endpoint_id=OuterRef("pk")))
        ))
        if request.GET.get("mac_address"):
            endpoints = endpoints.filter(mac_address=request.GET["mac_address"].strip())
        endpoints = list(endpoints)
        histories = {endpoint.pk: [] for endpoint in endpoints}

        samples = recent.filter(endpoint_id__in=histories).order_by()
        if health_filter in {"healthy", "warning", "critical"}:
            samples = samples.filter(health_status=health_filter)
        if interval == 3600:
            groups = samples.annotate(
                hour=TruncHour("timestamp", tzinfo=timezone.utc),
            ).values("endpoint_id", "hour").annotate(
                cpu=Avg("cpu_percent"), memory=Avg("memory_percent"),
                disk=Avg("disk_percent"), score=Avg("health_score", filter=Q(
                    health_status__in=("healthy", "warning", "critical"),
                )),
            ).order_by("endpoint_id", "-hour")
            for group in groups.iterator():
                history = histories[group["endpoint_id"]]
                if len(history) < limit:
                    history.append({
                        "timestamp": group["hour"].isoformat(), "cpu_percent": group["cpu"],
                        "memory_percent": group["memory"], "disk_percent": group["disk"],
                        "health_score": group["score"], "health_status": None,
                        "firewall_active": None, "antivirus_active": None,
                    })
        else:
            ranked = samples.annotate(sample_rank=Window(
                expression=RowNumber(), partition_by=[F("endpoint_id")],
                order_by=[F("timestamp").desc(), F("pk").desc()],
            )).filter(sample_rank__lte=limit).order_by("endpoint_id", "-timestamp", "-pk")
            for metric in ranked.iterator():
                histories[metric.endpoint_id].append({
                    "timestamp": metric.timestamp.isoformat(), "cpu_percent": metric.cpu_percent,
                    "memory_percent": metric.memory_percent, "disk_percent": metric.disk_percent,
                    "health_status": metric.health_status,
                    "health_score": metric.health_score if metric.health_status in ("healthy", "warning", "critical") else None,
                    "firewall_active": metric.firewall_active, "antivirus_active": metric.antivirus_active,
                })

        return JsonResponse({
            "endpoints": [
                {
                    "hostname": endpoint.hostname, "mac_address": endpoint.mac_address,
                    "presence": endpoint.presence, "health_status": current[1],
                    "health_score": current[0],
                    "history": list(reversed(histories[endpoint.pk])),
                    "history_count": len(histories[endpoint.pk]),
                }
                for endpoint in endpoints for current in (current_health(endpoint, now()),)
            ],
            "timestamp": now().isoformat(), "count": len(endpoints),
        })
    except Exception:
        logger.exception("Error fetching account-scoped metrics history")
        return JsonResponse({"error": "Metrics request failed"}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def record_health_snapshot(request):
    """Agents post health snapshot data to be stored in history.
    
    POST /api/endpoints/health-history/
    
    Body (JSON):
    {
        "hostname": "PC01",
        "mac_address": "AA:BB:CC:DD:EE:FF",
        "timestamp": "2026-09-01T12:34:56.123456",
        "cpu_percent": 45.2,
        "memory_percent": 50.0,
        "disk_percent": 50.0,
        "health_status": "healthy",
        "health_score": 82.5,
        "firewall_active": true,
        "antivirus_active": true
    }
    
    Returns:
    {
        "status": "ok",
        "message": "Metrics snapshot recorded",
        "id": 12345
    }
    """
    try:
        data = json.loads(request.body)
        
        hostname = data.get("hostname", "").strip()
        mac_address = data.get("mac_address", "").strip()
        
        if not hostname or not mac_address:
            return JsonResponse(
                {"error": "hostname and mac_address required"},
                status=400
            )
        
        # Find or verify endpoint exists
        try:
            endpoint = EndpointStatus.objects.get(mac_address=mac_address)
        except (EndpointStatus.DoesNotExist, EndpointStatus.MultipleObjectsReturned):
            return JsonResponse(
                {"error": f"Endpoint with MAC {mac_address} not found"},
                status=404
            )
        
        # Parse timestamp or use now
        timestamp_str = data.get("timestamp")
        if timestamp_str:
            try:
                # Try ISO format
                timestamp = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
            except (ValueError, AttributeError):
                timestamp = now()
        else:
            timestamp = now()
        
        # Create metrics history record
        metric_record = EndpointMetricsHistory.objects.create(
            endpoint=endpoint,
            timestamp=timestamp,
            cpu_percent=data.get("cpu_percent"),
            memory_percent=data.get("memory_percent"),
            disk_percent=data.get("disk_percent"),
            health_status=data.get("health_status", "healthy"),
            health_score=data.get("health_score", 100.0),
            firewall_active=data.get("firewall_active"),
            antivirus_active=data.get("antivirus_active"),
        )
        
        logger.info(
            f"Health snapshot recorded for {hostname} "
            f"(CPU: {data.get('cpu_percent')}%, "
            f"Memory: {data.get('memory_percent')}%, "
            f"Status: {data.get('health_status')})"
        )
        
        return JsonResponse({
            "status": "ok",
            "message": "Metrics snapshot recorded",
            "id": metric_record.id,
            "timestamp": now().isoformat()
        })
    
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    
    except Exception as e:
        logger.error(f"Error recording health snapshot: {e}")
        return JsonResponse({"error": "Metrics request failed"}, status=500)
