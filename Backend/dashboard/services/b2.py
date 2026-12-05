"""Shared S3-compatible Backblaze B2 client configuration."""

import boto3
from botocore.config import Config
from django.conf import settings


class B2Unavailable(Exception):
    """Storage credentials or endpoint are unusable."""


def b2_client():
    if not all((settings.B2_APPLICATION_KEY_ID, settings.B2_APPLICATION_KEY,
                settings.B2_BUCKET, settings.B2_REGION, settings.B2_ENDPOINT.startswith("https://"))):
        raise B2Unavailable("Audit storage is not configured")
    return boto3.client(
        "s3", endpoint_url=settings.B2_ENDPOINT, region_name=settings.B2_REGION,
        aws_access_key_id=settings.B2_APPLICATION_KEY_ID,
        aws_secret_access_key=settings.B2_APPLICATION_KEY,
        config=Config(
            signature_version="s3v4", connect_timeout=5, read_timeout=30,
            request_checksum_calculation="when_required",
            retries={"mode": "standard", "total_max_attempts": 3},
        ),
    )
