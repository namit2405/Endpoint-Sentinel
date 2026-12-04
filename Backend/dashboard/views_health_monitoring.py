"""Authenticated health and installed-software ingestion."""

from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .agent_telemetry import ingest


@csrf_exempt
@require_POST
def health_monitoring(request):
    return ingest(request, heartbeat=False)
