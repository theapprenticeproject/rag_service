"""Audio creation module for generating feedback audio and uploading it to GCS."""

from datetime import datetime
import mimetypes
import os
import frappe

from rag_service.audio.audio_helpers import get_tts_settings, synthesize_speech
from rag_service.utils.gcp_service_client import GCPServiceClient

DEFAULT_GCS_BUCKET_NAME = "tap-lms-tts-test-anmol"
DEFAULT_GCS_OBJECT_PREFIX = "audio_feedback"


def _resolve_gcs_target() -> tuple[str, str]:
	settings = get_tts_settings()
	bucket_name = (getattr(settings, "gcs_bucket_name", "") or "").strip() or DEFAULT_GCS_BUCKET_NAME
	object_prefix = (
		(getattr(settings, "gcs_object_prefix", "") or "").strip().strip("/")
		or DEFAULT_GCS_OBJECT_PREFIX
	)
	return bucket_name, object_prefix


def generate_feedback_audio(
	text: str,
	language_name: str,
	submission_id: str,
	tone: str | None = None,
) -> str:
	"""Generate speech audio from text, upload to GCS, and return the public URL."""
	if not text or not text.strip():
		raise ValueError("Text cannot be empty")

	if not submission_id:
		raise ValueError("Submission ID is required")

	filename_stem = f"feedback_{submission_id}"

	try:
		temp_dir = frappe.get_site_path("private", "tmp", "feedback_audio")
	except (AttributeError, RuntimeError):
		temp_dir = os.path.join(os.path.expanduser("~"), ".frappe_tmp", "feedback_audio")
	os.makedirs(temp_dir, exist_ok=True)

	local_audio_path = None

	try:
		local_audio_path = synthesize_speech(
			text=text,
			language_name=language_name,
			output_dir=temp_dir,
			filename_stem=filename_stem,
			tone=tone,
		)
		uploaded_filename = os.path.basename(local_audio_path)
		bucket_name, object_prefix = _resolve_gcs_target()
		timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
		object_name = f"{object_prefix}/{submission_id}/{timestamp}_{uploaded_filename}"
		content_type, _ = mimetypes.guess_type(local_audio_path)

		gcp_client = GCPServiceClient()
		return gcp_client.upload_file(
			local_path=local_audio_path,
			bucket_name=bucket_name,
			object_name=object_name,
			make_public=True,
			content_type=content_type or "audio/mpeg",
		)
	finally:
		if local_audio_path and os.path.exists(local_audio_path):
			try:
				os.remove(local_audio_path)
			except Exception as exc:
				frappe.logger().warning(
					f"Failed to delete temporary audio file {local_audio_path}: {exc}"
				)
