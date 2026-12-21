"""Unit tests for rag_service stock audio selection and TTS integration."""

import asyncio
import importlib
import json
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch


def _ensure_fake_frappe_and_deps():
	if "frappe" not in sys.modules:
		frappe_mod = types.ModuleType("frappe")

		class _DoesNotExistError(Exception):
			pass

		class _FakeDict(dict):
			def __getattr__(self, item):
				try:
					return self[item]
				except KeyError as exc:
					raise AttributeError(item) from exc

		frappe_mod.DoesNotExistError = _DoesNotExistError
		frappe_mod._dict = lambda d=None: _FakeDict(d or {})
		frappe_mod.logger = lambda *args, **kwargs: MagicMock()
		frappe_mod.log_error = MagicMock()
		frappe_mod.throw = MagicMock(side_effect=RuntimeError)
		frappe_mod.db = MagicMock()
		frappe_mod.get_doc = MagicMock()
		frappe_mod.get_single = MagicMock()
		frappe_mod.get_site_path = lambda *parts: os.path.join(os.path.expanduser("~"), *parts)
		sys.modules["frappe"] = frappe_mod

		model_mod = types.ModuleType("frappe.model")
		doc_mod = types.ModuleType("frappe.model.document")

		class _Document:
			pass

		doc_mod.Document = _Document
		sys.modules["frappe.model"] = model_mod
		sys.modules["frappe.model.document"] = doc_mod

	for mod_name in ("google", "google.cloud", "google.cloud.storage", "google.oauth2", "google.oauth2.service_account"):
		if mod_name not in sys.modules:
			sys.modules[mod_name] = types.ModuleType(mod_name)

	if "PIL" not in sys.modules:
		pil_mod = types.ModuleType("PIL")
		pil_img = types.ModuleType("PIL.Image")
		pil_mod.Image = pil_img
		sys.modules["PIL"] = pil_mod
		sys.modules["PIL.Image"] = pil_img

	for dep_name in ("pika", "cv2", "aiohttp", "langchain_core", "langchain_openai", "together"):
		if dep_name not in sys.modules:
			sys.modules[dep_name] = types.ModuleType(dep_name)


_ensure_fake_frappe_and_deps()

from rag_service.audio.audio_helpers import (  # noqa: E402
	DEFAULT_FALLBACK_TTS_PROVIDER,
	DEFAULT_TTS_PROVIDER,
	PROVIDER_REGISTRY,
	synthesize_speech,
)
from rag_service.audio.stock_feedback import (  # noqa: E402
	determine_stock_message_type,
	get_stock_feedback_entry,
)


class StockFeedbackResolutionTests(unittest.TestCase):
	def test_gnani_is_default_and_elevenlabs_is_fallback(self):
		self.assertEqual(DEFAULT_TTS_PROVIDER, "Gnani")
		self.assertEqual(DEFAULT_FALLBACK_TTS_PROVIDER, "ElevenLabs")
		self.assertEqual(set(PROVIDER_REGISTRY.keys()), {"Gnani", "ElevenLabs"})

	def test_synthesize_speech_falls_back_from_gnani_to_elevenlabs(self):
		gnani_provider = MagicMock()
		gnani_provider.synthesize.side_effect = RuntimeError("Gnani 503")
		elevenlabs_provider = MagicMock()
		elevenlabs_provider.synthesize.return_value = "/tmp/fallback_out.mp3"

		with patch("rag_service.audio.audio_helpers.get_tts_settings") as mock_settings, patch(
			"rag_service.audio.audio_helpers.get_tts_provider",
			side_effect=lambda name: gnani_provider if name == "Gnani" else elevenlabs_provider,
		):
			mock_settings.return_value = MagicMock(
				enabled=1, provider="Gnani", fallback_provider="ElevenLabs"
			)
			result = synthesize_speech("Hello", "English", "/tmp", "test_fb")

		self.assertEqual(result, "/tmp/fallback_out.mp3")
		gnani_provider.synthesize.assert_called_once()
		elevenlabs_provider.synthesize.assert_called_once()

	def test_plagiarism_and_ai_message_type_resolution(self):
		self.assertEqual(
			determine_stock_message_type({"plagiarism_output": {"is_ai_generated": True}}),
			"invalid_submission_ai",
		)
		self.assertEqual(
			determine_stock_message_type(
				{"plagiarism_output": {"is_plagiarized": True, "plagiarism_source": "peer"}}
			),
			"invalid_submission_peer_plagiarism",
		)
		self.assertEqual(
			determine_stock_message_type(
				{"plagiarism_output": {"is_plagiarized": True, "plagiarism_source": "self"}}
			),
			"invalid_submission_self_plagiarism",
		)
		self.assertEqual(
			determine_stock_message_type(
				{
					"plagiarism_output": {
						"is_plagiarized": True,
						"plagiarism_source": "self_cross_assignment",
					}
				}
			),
			"invalid_submission_self_plagiarism",
		)
		self.assertEqual(
			determine_stock_message_type(
				{"plagiarism_output": {"is_plagiarized": True, "plagiarism_source": "reference"}}
			),
			"invalid_submission_reference_plagiarism",
		)
		self.assertEqual(
			determine_stock_message_type(
				{"plagiarism_output": {"match_type": "resubmission_not_allowed"}}
			),
			"double_submission",
		)
		self.assertEqual(
			determine_stock_message_type({"overall_feedback_translated": "System error occurred"}),
			"resend_technical_issue",
		)
		self.assertEqual(
			determine_stock_message_type(
				{"overall_feedback_translated": "This submission does not match assignment requirements."}
			),
			"invalid_submission_wrong_work",
		)
		self.assertIsNone(
			determine_stock_message_type({"overall_feedback_translated": "Great drawing!"})
		)

	def test_stock_v2_json_contains_39_greeting_free_entries(self):
		v2_path = os.path.join(
			os.path.dirname(os.path.dirname(__file__)),
			"core",
			"stock_feedback_and_audio_v2.json",
		)
		if not os.path.exists(v2_path):
			self.skipTest("stock_feedback_and_audio_v2.json not generated yet")

		with open(v2_path, "r", encoding="utf-8") as f:
			data = json.load(f)

		total = sum(len(entries) for entries in data.values())
		self.assertEqual(total, 39)
		for lang, entries in data.items():
			for entry in entries:
				text = entry["translated_feedback"]
				for greeting in ("Hi Champ", "Hey champ", "चैंप", "चॅम्प", "चॅंप", "ਚੈਂਪ", "ਚੈੰਪ", "ಚಾಂಪ್"):
					self.assertNotIn(greeting, text, f"Greeting '{greeting}' remained in {lang}: {text}")
				self.assertTrue(entry["stock_audio_feedback_url"].startswith("https://"))

		# Hinglish resolves to Hindi; Kannada resend_unclear_photo falls back to resend_technical_issue
		entry_hi = get_stock_feedback_entry("invalid_submission_self_plagiarism", "Hinglish")
		self.assertTrue(entry_hi["audio_feedback_url"].endswith("invalid_submission_self_plagiarism_hindi.mp3"))
		entry_kn = get_stock_feedback_entry("resend_unclear_photo", "Kannada")
		self.assertTrue(entry_kn["audio_feedback_url"].endswith("resend_technical_issue_kannada.mp3"))


class FeedbackServiceAudioAttachmentTests(unittest.TestCase):
	def setUp(self):
		# Ensure rag_service.core dependencies can import cleanly without live Frappe bench
		for mod_name in (
			"rag_service.utils.queue_manager",
			"rag_service.feedback_utils.evaluation_generation",
			"rag_service.core.plagiarism_client",
		):
			if mod_name not in sys.modules:
				stub = types.ModuleType(mod_name)
				stub.QueueManager = MagicMock
				stub.EvaluationGenerator = MagicMock
				stub.PlagiarismClient = MagicMock
				sys.modules[mod_name] = stub

		from rag_service.core.feedback_service import FeedbackService

		self.service = FeedbackService()
		self.req = MagicMock()
		self.req.submission_id = "SUB-1001"
		self.req.language = "Hindi"

	def test_attach_audio_uses_stock_v2_on_flagged_submission(self):
		feedback = {
			"overall_feedback_translated": "original",
			"translation_language": "Hinglish",
			"plagiarism_output": {"is_plagiarized": True, "plagiarism_source": "self"},
		}
		fake_stock = {
			"translated_feedback": "लगता है आपने वही काम फिर से भेज दिया है।",
			"audio_feedback_url": "https://storage.googleapis.com/bucket/stock_audio_feedback_v2/hindi/invalid_submission_self_plagiarism_hindi.mp3",
		}
		with patch("rag_service.audio.stock_feedback.get_stock_feedback_entry", return_value=fake_stock):
			enriched = self.service._attach_audio_feedback(feedback, self.req)

		self.assertEqual(enriched["translation_language"], "Hindi")
		self.assertEqual(enriched["overall_feedback_translated"], fake_stock["translated_feedback"])
		self.assertEqual(enriched["feedback_audio_url"], fake_stock["audio_feedback_url"])
		self.assertEqual(enriched["stock_audio_message_type"], "invalid_submission_self_plagiarism")

	def test_attach_audio_calls_tts_for_regular_feedback(self):
		feedback = {
			"overall_feedback_translated": "आपका चित्र बहुत सुंदर है!",
			"translation_language": "Hindi",
			"plagiarism_output": {"is_plagiarized": False, "is_ai_generated": False},
		}
		with patch("rag_service.audio.audio_helpers.get_tts_settings") as mock_settings, patch(
			"rag_service.audio.audio_creation.generate_feedback_audio",
			return_value="https://storage.googleapis.com/bucket/audio_feedback/SUB-1001/feedback_SUB-1001.mp3",
		) as mock_gen:
			mock_settings.return_value = MagicMock(enabled=1)
			enriched = self.service._attach_audio_feedback(feedback, self.req)

		mock_gen.assert_called_once_with(
			text="आपका चित्र बहुत सुंदर है!",
			language_name="Hindi",
			submission_id="SUB-1001",
		)
		self.assertEqual(
			enriched["feedback_audio_url"],
			"https://storage.googleapis.com/bucket/audio_feedback/SUB-1001/feedback_SUB-1001.mp3",
		)

	def test_attach_audio_survives_tts_error(self):
		feedback = {
			"overall_feedback_translated": "Nice work!",
			"translation_language": "English",
		}
		with patch("rag_service.audio.audio_helpers.get_tts_settings") as mock_settings, patch(
			"rag_service.audio.audio_creation.generate_feedback_audio",
			side_effect=RuntimeError("Gnani timeout"),
		):
			mock_settings.return_value = MagicMock(enabled=1)
			enriched = self.service._attach_audio_feedback(feedback, self.req)

		self.assertNotIn("feedback_audio_url", enriched)


if __name__ == "__main__":
	unittest.main()
