from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0026_endpoint_telemetry")]

    operations = [
        migrations.AddField(
            model_name="endpointstatus", name="telemetry_observed_at",
            field=models.JSONField(null=True, blank=True),
        ),
    ]
