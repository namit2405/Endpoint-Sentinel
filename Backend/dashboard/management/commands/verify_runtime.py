"""Check database connectivity and schema without changing either."""

from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connections
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.exceptions import InconsistentMigrationHistory
from django.db.migrations.recorder import MigrationRecorder


class Command(BaseCommand):
    help = "Verify database connectivity and required migrations without applying changes."

    def add_arguments(self, parser):
        parser.add_argument(
            "--http", action="store_true",
            help="Also check local application readiness through the container's HTTP listener.",
        )

    def handle(self, *args, **options):
        connection = connections["default"]
        try:
            if not MigrationRecorder(connection).has_table():
                raise CommandError("Django migration history is missing. Apply the approved migration procedure.")
            executor = MigrationExecutor(connection)
            executor.loader.check_consistent_history(connection)
            pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
        except (DatabaseError, InconsistentMigrationHistory) as exc:
            raise CommandError("Database unavailable or Django migration history inconsistent.") from exc
        if pending:
            names = ", ".join(f"{migration.app_label}.{migration.name}" for migration, _ in pending)
            raise CommandError(f"Required migrations are missing: {names}. Run the separately approved migrator.")

        if options["http"]:
            request = Request(
                "http://127.0.0.1:8001/health/ready",
                headers={"Host": urlsplit(settings.AGENT_PUBLIC_ORIGIN).netloc},
            )
            try:
                with build_opener(ProxyHandler({})).open(request, timeout=3) as response:
                    if response.status != 200:
                        raise CommandError("Application readiness endpoint did not return HTTP 200.")
            except (URLError, TimeoutError) as exc:
                raise CommandError("Local application readiness endpoint is unavailable.") from exc
        self.stdout.write("Database schema is ready.")
        if settings.ENDPOINT_SENTINEL_PRODUCTION:
            if settings.B2_IMPORT_ENABLED:
                self.stdout.write(
                    f"Automatic B2 audit imports enabled at {settings.B2_IMPORT_INTERVAL_SECONDS}-second intervals."
                )
            else:
                self.stdout.write("Automatic B2 audit imports disabled.")
