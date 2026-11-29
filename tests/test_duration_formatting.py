#!/usr/bin/env python3
"""Duration display is shared without changing each consumer's input policy."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib/results"))


def load_consumer(path, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


history = load_consumer("lib/results/history.py", "forge_duration_history")
progress = load_consumer("lib/ui/progress.py", "forge_duration_progress")


class DurationFormattingTests(unittest.TestCase):
    def test_shared_format_at_unit_boundaries(self):
        self.assertIs(history.format_duration, progress.format_duration)
        for seconds, expected in (
            (0, "0 s"), (1, "1 s"), (59, "59 s"), (60, "1 m 0 s"),
            (61, "1 m 1 s"), (3599, "59 m 59 s"), (3600, "1 h 0 m 0 s"),
            (3661, "1 h 1 m 1 s"), (90061, "25 h 1 m 1 s"),
        ):
            with self.subTest(seconds=seconds):
                self.assertEqual(history.duration_text(seconds), expected)
                self.assertEqual(progress.duration_text(seconds), expected)

    def test_missing_history_is_localized_and_progress_preserves_rounding(self):
        from translate import tr
        for language in ("en", "es"):
            with patch.dict(os.environ, {"FORGE_LANGUAGE": language}):
                self.assertEqual(history.duration_text(None), tr("history.unknown", lang=language))
                self.assertEqual(history.duration_text(3661), "1 h 1 m 1 s")
                self.assertEqual(progress.duration_text(59.99), "59 s")
                self.assertEqual(progress.duration_text(60.99), "1 m 0 s")
                self.assertEqual(progress.duration_text(-2.7), "0 s")


if __name__ == "__main__":
    unittest.main()
