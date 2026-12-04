from django.contrib import admin
from django.urls import path, include
from dashboard.readiness import ready

urlpatterns = [
    path("health/ready", ready),
    path("admin/", admin.site.urls),
    path("", include("dashboard.urls")),
]
