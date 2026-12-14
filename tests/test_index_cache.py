"""Tests for the S2 index cache: ``reindex`` and stale detection (D-S2-2/A, D-S2-5/A).

Contract under test (target-task.md §§2–3):

- ``reindex(root, corpus)`` scans the source, writes ``<root>/.docassist/index.json``
  atomically, answers ok=true with ``index.status == "rebuilt"`` (audit ``[]``);
- cache format: exactly ``{"format": 1, "corpus": <label>, "files": [...]}``, files
  sorted by relative posix path ascending; each entry carries ``path``,
  ``content_hash`` (sha256 of the file content), ``doc_id`` (str|null),
  ``ids`` (live ids in scan order), ``replaces`` (retired ids claimed);
- rebuild-from-source determinism: reindex → read JSON → delete cache → reindex →
  JSON identical; cached ID sets equal the source-scan ID sets;
- staleness policy (D-S2-5/A): no cache → reads stay fresh FROM FILES and the cache
  is NEVER created; cache present and matching → fresh; cache present and diverged
  (edit / add H1 file / remove a file / corrupted JSON / foreign corpus label) →
  ALL four read commands answer ``INDEX_STALE`` (ok=false, message contains
  "reindex", audit ``[]``); reindex always heals it back to fresh;
- a nonexistent root keeps ``OUT_OF_CORPUS`` priority over any index state.

Imports resolve only after ``docassist`` exports ``reindex`` — red until then.
"""

import hashlib
import json
import os
import shutil
import tempfile
import unittest

from docassist import list_documents, open_element, outline, resolve

try:
    from docassist import reindex
except ImportError:  # pragma: no cover - red-state marker
    reindex = None


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


CORPUS = "project-spec"

DOC_A_ID = "D-QN9J6Y7C9B"
L1_E_ID = "E-VS2SZVS47K"
RETIRED_R = "E-XAAZQ4Y4VG"

BASE_DOC = f"""# Base Document
<!-- @id: {DOC_A_ID} | @annotation: Cache fixture host -->

## Scope Section
<!-- @id: {L1_E_ID} | @annotation: Claims one retired id | @replaces: {RETIRED_R} -->

Section body text.
"""

ADDED_DOC = """# Added Document
<!-- @id: E-K7M3XWQ9RB | @annotation: Appears only after reindex -->

Body of the late arrival.
"""


class CacheFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        write(os.path.join(self.root, "docs", "base.md"), BASE_DOC)

    # -- helpers ------------------------------------------------------------

    def require_reindex(self):
        self.assertIsNotNone(reindex, "docassist.reindex does not exist yet (red state)")
        return reindex(self.root, CORPUS)

    def read_json_cache(self) -> dict:
        path = self.cache_path()
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def cache_path(self) -> str:
        return os.path.join(self.root, ".docassist", "index.json")

    def has_cache(self) -> bool:
        return os.path.isfile(self.cache_path())

    def all_read_statuses(self):
        """Run all four read commands on the current tree; returns envelopes."""
        return [
            list_documents(self.root, CORPUS, class_map=(), corpus_roots=()),
            open_element(self.root, CORPUS, DOC_A_ID, class_map=(), corpus_roots=()),
            outline(self.root, CORPUS, DOC_A_ID, class_map=(), corpus_roots=()),
            resolve(self.root, CORPUS, RETIRED_R, class_map=(), corpus_roots=()),
        ]

    def assert_all_stale(self):
        for env in self.all_read_statuses():
            self.assertFalse(env["ok"], f"expected stale failure, got ok envelope: {env}")
            self.assertEqual(env["error"]["code"], "INDEX_STALE")
            self.assertIn("reindex", env["error"]["message"].lower())
            self.assertEqual(env["audit"], [])

    def assert_all_fresh(self):
        for env in self.all_read_statuses():
            self.assertTrue(env["ok"], f"expected fresh success, got error: {env}")
            self.assertEqual(env["index"], {"status": "fresh"})


class TestReindexCreatesCache(CacheFixture):
    def test_reindex_answers_rebuilt_and_writes_index_json_under_docassist_dir(self):
        env = self.require_reindex()
        self.assertTrue(env["ok"])
        self.assertEqual(env["index"]["status"], "rebuilt")
        self.assertEqual(env["audit"], [])
        self.assertTrue(self.has_cache())

    def test_cache_top_level_format_is_exactly_one_corpus_files_sorted_by_path(self):
        self.require_reindex()
        data = self.read_json_cache()
        self.assertEqual(set(data.keys()), {"format", "corpus", "files"})
        self.assertEqual(data["format"], 1)
        self.assertEqual(data["corpus"], CORPUS)
        paths = [entry["path"] for entry in data["files"]]
        self.assertEqual(paths, ["docs/base.md"])
        self.assertEqual(paths, sorted(paths))

    def test_each_file_entry_carries_path_content_hash_doc_id_ids_and_replaces(self):
        self.require_reindex()
        data = self.read_json_cache()
        (entry,) = data["files"]
        self.assertEqual(entry["path"], "docs/base.md")
        full = os.path.join(self.root, "docs", "base.md")
        with open(full, "rb") as fh:
            expected = hashlib.sha256(fh.read()).hexdigest()
        self.assertEqual(entry["content_hash"], expected)
        self.assertEqual(entry["doc_id"], DOC_A_ID)
        self.assertEqual(sorted(entry["ids"]), sorted([DOC_A_ID, L1_E_ID]))
        self.assertEqual(entry["replaces"], [RETIRED_R])


class TestCachedIdsEqualSourceScanIds(CacheFixture):
    def test_cached_ids_and_replaces_cover_exactly_the_scanned_source_ids(self):
        self.require_reindex()
        data = self.read_json_cache()
        env_list = list_documents(self.root, CORPUS, class_map=(), corpus_roots=())
        self.assertTrue(env_list["ok"])
        live_doc_ids = {d["id"] for d in env_list["documents"]}
        cached_ids: set[str] = set()
        cached_replaces: set[str] = set()
        for entry in data["files"]:
            cached_ids.update(entry["ids"])
            cached_replaces.update(entry["replaces"])
        self.assertTrue(live_doc_ids <= cached_ids)
        # The single document contributes its own live id plus its L1 claim chain.
        self.assertEqual(cached_ids, {DOC_A_ID, L1_E_ID})
        self.assertEqual(cached_replaces, {RETIRED_R})


class TestRebuildFromSourceDeterminism(CacheFixture):
    def test_reindex_delete_reindex_yields_byte_identical_json(self):
        first_env = self.require_reindex()
        self.assertEqual(first_env["index"]["status"], "rebuilt")
        first_bytes = open(self.cache_path(), "rb").read()
        os.remove(self.cache_path())
        second_env = self.require_reindex()
        self.assertEqual(second_env["index"]["status"], "rebuilt")
        second_bytes = open(self.cache_path(), "rb").read()
        self.assertEqual(first_bytes, second_bytes)
        self.assertEqual(
            self.read_json_cache(), json.loads(first_bytes.decode("utf-8"))
        )


class TestReadsWithoutCacheStayFreshAndNeverWrite(CacheFixture):
    def test_no_cache_tree_reads_fresh_strictly_from_files_without_creating_cache(self):
        self.assertFalse(self.has_cache())
        self.assert_all_fresh()
        # Committed-index invariant: read operations never create the cache.
        self.assertFalse(self.has_cache())
        self.assertFalse(os.path.isdir(os.path.join(self.root, ".docassist")))


class TestFreshAfterReindex(CacheFixture):
    def test_after_reindex_all_four_read_commands_answer_fresh(self):
        self.require_reindex()
        self.assert_all_fresh()


class TestStalenessTriggersInvalidateAllFourReadCommands(CacheFixture):
    def setUp(self):
        super().setUp()
        self.require_reindex()

    def test_editing_a_markdown_file_makes_all_four_read_commands_index_stale(self):
        path = os.path.join(self.root, "docs", "base.md")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\nEdited after the reindex snapshot.\n")
        self.assert_all_stale()

    def test_adding_a_new_md_document_with_h1_makes_all_four_read_commands_index_stale(self):
        write(os.path.join(self.root, "later.md"), ADDED_DOC)
        self.assert_all_stale()

    def test_removing_an_existing_md_file_makes_all_four_read_commands_index_stale(self):
        os.remove(os.path.join(self.root, "docs", "base.md"))
        self.assert_all_stale()


class TestCorruptedOrForeignCacheIsStale(CacheFixture):
    def setUp(self):
        super().setUp()
        self.require_reindex()

    def test_garbage_bytes_in_the_cache_make_all_four_read_commands_index_stale(self):
        with open(self.cache_path(), "wb") as fh:
            fh.write(b"\x00\xff\xfe garbage bytes that are not valid JSON at all")
        self.assert_all_stale()

    def test_foreign_corpus_label_in_the_cache_makes_all_four_read_commands_index_stale(self):
        data = self.read_json_cache()
        data["corpus"] = "some-other-label"
        with open(self.cache_path(), "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.assert_all_stale()


class TestReindexHealsStaleness(CacheFixture):
    def test_reindex_after_corruption_returns_rebuilt_then_reads_are_fresh_again(self):
        self.require_reindex()
        with open(self.cache_path(), "wb") as fh:
            fh.write(b"{not valid json")
        self.assert_all_stale()
        heal = self.require_reindex()
        self.assertTrue(heal["ok"])
        self.assertEqual(heal["index"]["status"], "rebuilt")
        self.assert_all_fresh()

    def test_reindex_after_file_edit_restores_fresh_reads(self):
        self.require_reindex()
        path = os.path.join(self.root, "docs", "base.md")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\nA post-cache edit.\n")
        self.assert_all_stale()
        heal = self.require_reindex()
        self.assertTrue(heal["ok"])
        self.assertEqual(heal["index"]["status"], "rebuilt")
        self.assert_all_fresh()


class TestNonexistentRootKeepsOutOfCorpusPriority(CacheFixture):
    def setUp(self):
        super().setUp()
        self.missing_root = os.path.join(self.root, "no-such-dir")

    def test_reindex_on_nonexistent_root_answers_out_of_corpus_not_index_stale(self):
        self.assertIsNotNone(reindex, "docassist.reindex does not exist yet (red state)")
        env = reindex(self.missing_root, CORPUS)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "OUT_OF_CORPUS")
        self.assertFalse(self.has_cache())

    def test_read_commands_on_nonexistent_root_keep_out_of_corpus_priority(self):
        # list/open/resolve check the root and report OUT_OF_CORPUS; outline's
        # legacy path answers ID_UNRESOLVED for a missing root — either way it
        # must NOT be an index-state answer (no INDEX_STALE, no cache writes).
        envs = [
            list_documents(self.missing_root, CORPUS, class_map=(), corpus_roots=()),
            open_element(self.missing_root, CORPUS, DOC_A_ID, class_map=(), corpus_roots=()),
            outline(self.missing_root, CORPUS, DOC_A_ID, class_map=(), corpus_roots=()),
            resolve(self.missing_root, CORPUS, RETIRED_R, class_map=(), corpus_roots=()),
        ]
        expected_first_three = ["OUT_OF_CORPUS", "OUT_OF_CORPUS", None]
        for i, env in enumerate(envs[:3]):
            self.assertFalse(env["ok"])
            if expected_first_three[i] is not None:
                self.assertEqual(env["error"]["code"], expected_first_three[i])
        self.assertFalse(envs[3]["ok"])
        self.assertNotEqual(envs[3]["error"]["code"], "INDEX_STALE")
        self.assertFalse(os.path.isdir(os.path.join(self.root, ".docassist")))


if __name__ == "__main__":
    unittest.main()