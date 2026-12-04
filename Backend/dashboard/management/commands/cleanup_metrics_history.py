"""Bounded retention for telemetry samples only."""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.utils.timezone import now

from dashboard.models import EndpointMetricsHistory


class Command(BaseCommand):
    help = "Preview or delete one bounded batch of expired telemetry history."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        days = settings.METRICS_RETENTION_DAYS
        if not days:
            self.stdout.write("Metrics retention is disabled.")
            return
        cutoff = now() - timedelta(days=days)
        expired = EndpointMetricsHistory.objects.filter(timestamp__lt=cutoff).order_by("timestamp", "pk")
        batch = settings.METRICS_CLEANUP_BATCH_SIZE
        if not options["apply"]:
            count = len(list(expired.values_list("pk", flat=True)[:batch]))
            self.stdout.write(f"Up to {count} metrics-only rows would be removed in this batch.")
            return
        with transaction.atomic():
            if connection.features.has_select_for_update_skip_locked:
                expired = expired.select_for_update(skip_locked=True)
            ids = list(expired.values_list("pk", flat=True)[:batch])
            _, by_table = EndpointMetricsHistory.objects.filter(pk__in=ids, timestamp__lt=cutoff).delete()
        count = by_table.get(EndpointMetricsHistory._meta.label, 0)
        self.stdout.write(f"Removed {count} expired metrics rows.")
