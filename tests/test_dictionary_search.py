"""Check lexical relevance and preserve evidence while matching script aliases."""
import copy
import unittest

from dictionary_search import DictionarySearch


def record(text, meaning, kind="word", citation=""):
    return {"text": text, "kind": kind, "unicode": " ".join(f"U+{ord(c):X}" for c in text),
            "definitions": [{"text": meaning}], "pronunciations": [],
            "source_records": [{"record_id": citation}],
            "quality_status": "specific_gloss_pending" if not meaning else "no_automatic_quality_flags"}


class SearchTests(unittest.TestCase):
    def test_exact_meaning_precedes_substring_and_source_only_matches(self):
        rows = [record("𗀁𗀁", "other", citation="mountain"),
                record("𗀂𗀂", "high mountain"), record("𗀃𗀃", "mountain")]
        original = copy.deepcopy(rows)
        matches, counts = DictionarySearch(rows).find("mountain", "all")
        self.assertEqual([r["text"] for r in matches], ["𗀃𗀃", "𗀂𗀂", "𗀁𗀁"])
        self.assertEqual(counts, {"word": 3, "character": 0})
        self.assertEqual(rows, original)

    def test_exact_word_precedes_words_containing_it(self):
        rows = [record("𗀄𗀔𗀁", "long"), record("𗀄𗀔", "short")]
        matches, _ = DictionarySearch(rows).find("𗀄𗀔", "word")
        self.assertEqual(matches[0]["text"], "𗀄𗀔")

    def test_empty_gloss_retains_quality_flag_without_invented_definition(self):
        row = record("𗀄𗀔", "")
        matches, _ = DictionarySearch([row]).find("𗀄𗀔", "word")
        self.assertEqual(matches[0], row)
        self.assertEqual(matches[0]["quality_status"], "specific_gloss_pending")


if __name__ == "__main__":
    unittest.main()
