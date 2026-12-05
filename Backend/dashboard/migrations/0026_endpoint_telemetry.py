from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0025_add_installed_apps")]

    operations = [
        migrations.AddField(
            model_name="endpointstatus", name=name,
            field=models.DateTimeField(null=True, blank=True),
        )
        for name in ("last_inventory_check", "health_sample_at", "inventory_sample_at")
    ] + [
        migrations.AddField(
            model_name="endpointstatus", name=name,
            field=models.JSONField(null=True, blank=True),
        )
        for name in ("user_sessions", "network")
    ] + [
        migrations.AddField(
            model_name="endpointdevice", name="agent_token_digest",
            field=models.CharField(blank=True, null=True, max_length=64),
        ),
        migrations.AddField(
            model_name="endpointdevice", name="agent_enforced_at",
            field=models.DateTimeField(null=True, blank=True),
        ),
    ]
