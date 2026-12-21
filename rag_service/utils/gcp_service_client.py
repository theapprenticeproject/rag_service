import json
import mimetypes
import os
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse, unquote

import frappe
from google.cloud import storage
from google.oauth2 import service_account

from .media_types import detect_image_mime_type


class GCPServiceClient:
    """Shared GCP client factory/helpers using credentials stored in Frappe."""

    def __init__(self):
        settings = frappe.get_single("GCS Settings")
        raw_key = (settings.get("credentials_json") or "").strip()
        if not raw_key:
            raise ValueError("GCS Settings.credentials_json is required")

        try:
            self.key_data = json.loads(raw_key)
        except json.JSONDecodeError as exc:
            raise ValueError("GCS Settings.credentials_json must contain valid JSON") from exc

        self.project_id = settings.get("project_id") or self.key_data.get("project_id")
        credentials = service_account.Credentials.from_service_account_info(self.key_data)
        self.client = storage.Client(project=self.project_id, credentials=credentials)

    def download_media(self, media_url: str) -> Dict:
        bucket_name, object_name = self._parse_gcs_url(media_url)
        blob = self.client.bucket(bucket_name).blob(object_name)

        suffix = Path(object_name).suffix or ""
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as temp_file:
            temp_path = temp_file.name

        blob.download_to_filename(temp_path)
        with open(temp_path, "rb") as media_file:
            content = media_file.read()
        mime_type = (
            detect_image_mime_type(content)
            or blob.content_type
            or mimetypes.guess_type(object_name)[0]
            or "application/octet-stream"
        )

        return {
            "bucket": bucket_name,
            "object_name": object_name,
            "local_path": temp_path,
            "mime_type": mime_type,
            "content": content,
            "filename": os.path.basename(object_name),
        }

    def cleanup(self, media_asset: Optional[Dict]) -> None:
        if not media_asset:
            return

        local_path = media_asset.get("local_path")
        if local_path and os.path.exists(local_path):
            os.remove(local_path)

    def signed_url(self, media_url: str, expires_seconds: int = 3600) -> str:
        """Return a short-lived V4 signed GET URL for a GCS object, so an external
        service (e.g. Kaapi) can fetch a private object over plain HTTPS. Uses the
        service-account credentials already configured in GCS Settings."""
        bucket_name, object_name = self._parse_gcs_url(media_url)
        blob = self.client.bucket(bucket_name).blob(object_name)
        return blob.generate_signed_url(
            version="v4",
            expiration=timedelta(seconds=expires_seconds),
            method="GET",
        )

    def _parse_gcs_url(self, media_url: str) -> Tuple[str, str]:
        parsed = urlparse(media_url)

        if parsed.scheme == "gs":
            bucket = parsed.netloc
            object_name = parsed.path.lstrip("/")
            return bucket, unquote(object_name)

        host = parsed.netloc.lower()
        path = parsed.path.lstrip("/")

        if host == "storage.googleapis.com":
            bucket, object_name = path.split("/", 1)
            return bucket, unquote(object_name)

        if host.endswith(".storage.googleapis.com"):
            bucket = host[: -len(".storage.googleapis.com")]
            return bucket, unquote(path)

        if host == "storage.cloud.google.com":
            bucket, object_name = path.split("/", 1)
            return bucket, unquote(object_name)

        raise ValueError(f"Unsupported GCS media URL format: {media_url}")

    def upload_file(
        self,
        local_path: str,
        bucket_name: str,
        object_name: str,
        make_public: bool = True,
        content_type: Optional[str] = None,
    ) -> str:
        """Upload a local file to GCS and return its public URL."""
        if not os.path.exists(local_path):
            raise FileNotFoundError(f"Local file not found: {local_path}")
        if not bucket_name:
            raise ValueError("bucket_name is required for GCS upload")

        normalized_object = object_name.lstrip("/")
        bucket = self.client.bucket(bucket_name)
        blob = bucket.blob(normalized_object)
        if content_type:
            blob.content_type = content_type
        blob.upload_from_filename(local_path)

        if make_public:
            try:
                blob.make_public()
            except Exception as exc:
                frappe.logger().warning(
                    f"Could not set object ACL public on {normalized_object}: {exc}"
                )

        return blob.public_url or f"https://storage.googleapis.com/{bucket_name}/{normalized_object}"
