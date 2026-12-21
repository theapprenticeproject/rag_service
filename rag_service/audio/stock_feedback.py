"""Greeting-free stock feedback resolution and lookup for rag_service."""

import json
import os
from typing import Any, Dict, Optional
import frappe

_STOCK_FEEDBACK_CACHE: Optional[Dict[str, Any]] = None
_STOCK_JSON_PATH = os.path.join(
	os.path.dirname(os.path.dirname(__file__)), "core", "stock_feedback_and_audio_v2.json"
)

PLAGIARISM_SOURCE_TO_MESSAGE_TYPE = {
	"peer": "invalid_submission_peer_plagiarism",
	"peer_collusion": "invalid_submission_peer_plagiarism",
	"self": "invalid_submission_self_plagiarism",
	"self_cross_assignment": "invalid_submission_self_plagiarism",
	"self_late_resubmission": "invalid_submission_self_plagiarism",
	"reference": "invalid_submission_reference_plagiarism",
}

MESSAGE_TYPE_FALLBACKS = {
	"resend_unclear_photo": "resend_technical_issue",
}


def load_stock_feedback_data(force_reload: bool = False) -> Dict[str, Any]:
	"""Load and cache the greeting-free v2 stock feedback catalog."""
	global _STOCK_FEEDBACK_CACHE
	if _STOCK_FEEDBACK_CACHE is not None and not force_reload:
		return _STOCK_FEEDBACK_CACHE

	try:
		with open(_STOCK_JSON_PATH, "r", encoding="utf-8") as f:
			_STOCK_FEEDBACK_CACHE = json.load(f)
	except FileNotFoundError:
		frappe.logger().error(f"Stock feedback v2 file not found at {_STOCK_JSON_PATH}")
		_STOCK_FEEDBACK_CACHE = {}
	except json.JSONDecodeError as exc:
		frappe.logger().error(f"Invalid JSON in stock feedback v2 file: {exc}")
		_STOCK_FEEDBACK_CACHE = {}

	return _STOCK_FEEDBACK_CACHE


def normalize_stock_language(language_name: str | None) -> str:
	"""Normalize language labels (including Hinglish -> Hindi) for stock lookups."""
	normalized = (language_name or "").strip()
	if not normalized:
		return "English"
	if normalized.lower() == "hinglish":
		return "Hindi"
	return normalized


def _find_entry(language_entries: list[Dict[str, Any]], message_type: str) -> Optional[Dict[str, Any]]:
	for entry in language_entries:
		if entry.get("message_type") == message_type:
			return entry
	fallback_type = MESSAGE_TYPE_FALLBACKS.get(message_type)
	if fallback_type:
		for entry in language_entries:
			if entry.get("message_type") == fallback_type:
				return entry
	return None


def get_stock_feedback_entry(message_type: str, language_name: str) -> Dict[str, Optional[str]]:
	"""Return translated_feedback and audio_feedback_url for a stock message_type and language."""
	if not message_type:
		return {"translated_feedback": None, "audio_feedback_url": None}

	stock_data = load_stock_feedback_data()
	target_language = normalize_stock_language(language_name)

	language_entries = None
	for key, entries in stock_data.items():
		if key.lower() == target_language.lower():
			language_entries = entries
			break

	if not language_entries:
		return {"translated_feedback": None, "audio_feedback_url": None}

	entry = _find_entry(language_entries, message_type)
	if not entry:
		return {"translated_feedback": None, "audio_feedback_url": None}

	return {
		"translated_feedback": entry.get("translated_feedback"),
		"audio_feedback_url": entry.get("stock_audio_feedback_url"),
	}


def determine_stock_message_type(feedback: Dict[str, Any]) -> Optional[str]:
	"""Determine whether a feedback payload maps to a stock message class."""
	plagiarism_output = feedback.get("plagiarism_output") or {}
	is_ai_generated = bool(plagiarism_output.get("is_ai_generated"))
	is_plagiarized = bool(plagiarism_output.get("is_plagiarized"))
	match_type = (plagiarism_output.get("match_type") or "").strip().lower()
	plagiarism_source = (plagiarism_output.get("plagiarism_source") or "").strip().lower()

	if is_ai_generated:
		return "invalid_submission_ai"

	if is_plagiarized:
		return PLAGIARISM_SOURCE_TO_MESSAGE_TYPE.get(
			plagiarism_source, "invalid_submission_peer_plagiarism"
		)

	if match_type == "resubmission_not_allowed":
		return "double_submission"

	explicit_type = (feedback.get("message_type") or "").strip()
	if explicit_type:
		return explicit_type

	translated_lower = (
		feedback.get("overall_feedback_translated") or feedback.get("overall_feedback") or ""
	).lower()

	if "system error" in translated_lower:
		return "resend_technical_issue"
	if "submission does not match assignment requirements" in translated_lower:
		return "invalid_submission_wrong_work"
	if "already submitted this activity" in translated_lower:
		return "double_submission"

	return None
