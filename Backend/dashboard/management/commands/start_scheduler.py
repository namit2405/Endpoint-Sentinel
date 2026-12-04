"""Run explicitly enabled maintenance jobs without an external scheduler dependency."""

import logging
import time

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Run the configured B2 importer and bounded metrics retention in a single worker."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        jobs = {}
        if settings.B2_IMPORT_ENABLED:
            jobs["fetch_b2_reports"] = (settings.B2_IMPORT_INTERVAL_SECONDS, {})
        if settings.METRICS_RETENTION_DAYS:
            jobs["cleanup_metrics_history"] = (60, {"apply": True})
        if not jobs:
            if options["once"]:
                return
            # Supervisor leaves this process running when maintenance is disabled.
            while True:
                time.sleep(60)
        due = dict.fromkeys(jobs, 0)
        while True:
            failures = []
            for name, (interval, kwargs) in jobs.items():
                if time.monotonic() >= due[name]:
                    try:
                        call_command(name, **kwargs)
                    except Exception:
                        logger.exception("Scheduled maintenance failed: %s", name)
                        failures.append(name)
                    finally:
                        due[name] = time.monotonic() + interval
            if options["once"]:
                if failures:
                    raise CommandError("A scheduled maintenance job failed.")
                return
            time.sleep(max(0, min(due.values()) - time.monotonic()))
