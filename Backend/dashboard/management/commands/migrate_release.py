"""Constrained forward migration for explicitly approved additive releases."""

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder


TARGET = ("dashboard", "0026_endpoint_telemetry")
FRESHNESS_TARGET = ("dashboard", "0027_endpoint_measurement_freshness")


class Command(BaseCommand):
    help = "Plan or explicitly apply the approved additive endpoint migrations."

    def add_arguments(self, parser):
        parser.add_argument("--expected-database", required=True)
        parser.add_argument("--release", choices=("0026", "0027"), default="0026")
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("The release migrator requires PostgreSQL.")
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database()")
                actual = cursor.fetchone()[0]
                if actual != options["expected_database"]:
                    raise CommandError("Database identity differs from the explicitly expected database.")
                cursor.execute("SET LOCAL lock_timeout = '5s'")
                cursor.execute("SET LOCAL statement_timeout = '60s'")
                cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [753262026])
                if not cursor.fetchone()[0]:
                    raise CommandError("Another release migration is in progress.")
            if not MigrationRecorder(connection).has_table():
                raise CommandError("Existing migration history is missing. Initialization is outside this procedure.")
            executor = MigrationExecutor(connection)
            executor.loader.check_consistent_history(connection)
            target = FRESHNESS_TARGET if options["release"] == "0027" else TARGET
            plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
            if not plan:
                self.stdout.write("All required migrations are already applied.")
                return
            pending = [(item.app_label, item.name, backwards) for item, backwards in plan]
            allowed = [(*target, False)]
            if target == TARGET:
                allowed.append((*FRESHNESS_TARGET, False))
                if pending == [(*FRESHNESS_TARGET, False)]:
                    self.stdout.write("0026 is already applied. 0027 requires separate authorization.")
                    return
            if pending != allowed and pending != [(*target, False)]:
                raise CommandError(f"Pending migration plan is outside the approved forward-only {options['release']} migration.")
            self.stdout.write(f"Approved migration target is {'.'.join(target)}.")
            if options["apply"]:
                call_command("migrate", *target, interactive=False, verbosity=options["verbosity"])
