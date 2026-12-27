from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0030_windows_deployment_batches")]

    operations = [
        migrations.AddField(
            model_name="endpointdevice",
            name="location",
            field=models.CharField(max_length=120, blank=True, null=True),
        ),
    ]
