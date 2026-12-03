import os, django, sys
os.environ["ENDPOINT_SENTINEL_ENV_FILE"] = ".env.development"
sys.path.insert(0, ".")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
django.setup()

from dashboard.models import EndpointStatus

ep = EndpointStatus.objects.get(mac_address="00:0C:29:9F:5F:78")
print(f"Hostname: {ep.hostname}")
print(f"installed_apps count: {len(ep.installed_apps) if ep.installed_apps else 0}")
print(f"running_apps count: {len(ep.running_apps) if ep.running_apps else 0}")
print(f"last_health_check: {ep.last_health_check}")
if ep.installed_apps:
    print(f"First 3 apps: {ep.installed_apps[:3]}")
else:
    print("installed_apps is EMPTY")
