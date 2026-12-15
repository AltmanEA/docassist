"""Transport-contract tests for slice S4a: ``changed_paths`` + call contract text.

Contract under test (target-task.md §Goal items 1–4, operator decision D-S4-3=A):

1. Every successful ``apply`` ok-envelope gains a key ``"changed_paths"`` —
   a list of corpus-relative POSIX paths of EVERY file the operation wrote,
   relative to ``--root`` (same convention as ``doc.path`` elsewhere), order
   document → changelog → cache (when present):

   - normal apply, NO pre-existing cache: ``[doc_rel, changelog_rel]``
     (an absent cache is never created, so it is NOT listed);
   - normal apply WITH a pre-existing (fresh) cache: the refreshed cache rel
     path ``".docassist/index.json"`` joins the list at the END;
   - heal arm (``applied.fix == "changelog-completed"``): the document is NOT
     rewritten, so ONLY the changelog lands — ``[changelog_rel]`` plus the
     cache rel when a cache existed (this scenario keeps the cache absent,
     per the S3c crash replication); the missing doc path is THE key
     discriminator for the caller's commit manifest.

2. A successful ``prepare`` ok-envelope carries ``"changed_paths": []`` —
   prepare writes nothing; the key makes the contract symmetric.

3. Error envelopes are UNCHANGED: an ``ok=false`` envelope (ID_UNRESOLVED
   exercised here) has NO ``"changed_paths"`` key at all.

4. Prose contract: ``docassist/README.md`` exists and covers the call
   contract verbatim-consistent with design §5 — actors summary, the
   prepare→chat approval→apply→caller-side-commit flow, digest binding,
   docassist never commits (git is only the read-only drift probe), and
   ``changed_paths`` being the caller's commit manifest for ONE atomic
   transport commit. Tested as six required words (case-insensitive), each
   of which forces its contract point into the prose: "prepare", "apply",
   "digest", "changed_paths", "commit", "operator", "never commits".

Fixture style mirrors tests/test_apply.py / tests/test_integrity_s3c.py:
ids generated programmatically via mk_id (fail-fast pairwise-uniqueness
assert over ALL constants; literals checked through ID_RE at import); every
digest produced by a REAL prepare run against the fixture tree, never
hardcoded. Imports inside test bodies so the module fails case-by-case red
while S4a is unimplemented.
"""

import os
import tempfile
import unittest

from docassist.metadata import ID_RE


def mk_id(prefix: str, salt: int) -> str:
    """Deterministic, alphabet-checked D1-A token: prefix + 10 valid chars."""
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # excludes I, L, O, U
    body = "".join(alphabet[(salt * (i + 3) + i * 11) % len(alphabet)] for i in range(10))
    token = prefix + body
    assert ID_RE.match(token), f"fixture id generation broke: {token!r}"
    return token


# -- Fixture identifiers -------------------------------------------------------
# Distinct salts (mk_id bodies collide mod 32 otherwise); the fail-fast guard
# below enforces pairwise uniqueness of EVERY declared token.

HOST_DOC_ID = mk_id("D-", 2)      # the applied document
PARENT_L1_ID = mk_id("E-", 18)    # replace_body target inside HOST_DOC
SECOND_L1_ID = mk_id("E-", 21)    # untouched neighbour section
DEAD_TOKEN = mk_id("E-", 25)      # well-formed id resolving nowhere

_ALL_FIXTURE_IDS = (
    HOST_DOC_ID, PARENT_L1_ID, SECOND_L1_ID, DEAD_TOKEN,
)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "project-spec"

#: Canonical relative paths under the fixture root (POSIX, root-relative).
DOC_REL = "docs/host.md"
CHANGELOG_REL = "CHANGELOGS/project-spec.md"
CACHE_REL = ".docassist/index.json"

GOOD_HASH = "a" * 64  # well-formed placeholder 64-hex hash


# -- Fixture documents ---------------------------------------------------------

HOST_DOC = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host annot -->

Intro paragraph.

## Section One
<!-- @id: {PARENT_L1_ID} | @annotation: first section -->

Body of section one.

## Section Two
<!-- @id: {SECOND_L1_ID} | @annotation: second section -->

Second body.
"""

#: Repo-root location of the call-contract README (design §5 / target-task §Goal 4).
README_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "docassist", "README.md")


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def ref_hash_of(element_id: str, text: str = None) -> str:
    """Reference precondition hash of *element_id* through the implementation
    seam (value contract lives in tests/test_intent.py)."""
    from docassist.intent import subtree_hash
    from docassist.read import _iter_elements
    from docassist.tree import parse_document

    result = parse_document(text or HOST_DOC, path=DOC_REL)
    assert result.document is not None
    for el in _iter_elements(result.document):
        if el.id == element_id:
            return subtree_hash(el)
    raise AssertionError(f"element {element_id} missing from the fixture tree")


class TransportFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        self.make_file(DOC_REL, HOST_DOC)

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def host_path(self) -> str:
        return os.path.join(self.root, *DOC_REL.split("/"))

    def default_changelog_path(self) -> str:
        return os.path.join(self.root, *CHANGELOG_REL.split("/"))

    def intent(self, intent_id: str = "intent-host-rework", **overrides) -> dict:
        payload = {
            "intent_id": intent_id,
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "0",
            "summary": "Rework the Section One body.",
            "ops": [
                {
                    "op": "replace_body",
                    "target": {"element_id": PARENT_L1_ID},
                    "precondition_hash": ref_hash_of(PARENT_L1_ID),
                    "body": "Fully rewritten section body.",
                    "rationale": "Section text went stale.",
                    "annotation_reviewed": False,
                }
            ],
        }
        payload.update(overrides)
        return payload

    def do_apply(self, intent=None, digest=None, **kwargs):
        """Prepare-first digest flow (mirrors tests/test_apply.py).

        With *digest* None a real prepare run over the live tree supplies the
        digest; pass an explicit string to drive gates the pristine prepare
        would refuse itself.
        """
        from docassist.intent import validate_intent
        from docassist.write import apply as apply_fn, prepare

        source_intent = intent if intent is not None else self.intent()
        if digest is None:
            violations = validate_intent(source_intent)
            self.assertEqual(violations, [],
                             f"fixture intent violates schema: {violations}")
            prep_env = prepare(self.root, CORPUS, source_intent)
            self.assertTrue(prep_env["ok"], f"prepare must succeed: {prep_env}")
            good_digest = prep_env["report"]["intent_digest"]
        else:
            good_digest = digest
        kwargs.setdefault("_mint_override", lambda taken: DEAD_TOKEN)
        return apply_fn(self.root, CORPUS, source_intent, good_digest, **kwargs)

    def heal_digest_for(self, healed_intent: dict) -> str:
        """Digest apply recomputes for *healed_intent* over the CURRENT tree
        (gate 7 formulation: intent as delivered + declared preconditions,
        keyed by resolved identity in prepare's exact entry shape). Mirrors
        tests/test_integrity_s3c.py::heal_digest_for."""
        from docassist.intent import intent_digest
        from docassist.write import prepare

        prep_env = prepare(self.root, CORPUS, healed_intent)
        self.assertTrue(prep_env["ok"], f"prepare must succeed: {prep_env}")
        preimages = [
            {"element_id": p["element_id"], "hash": p["precondition_hash"]}
            if "element_id" in p else
            {"parent_id": p["parent_id"], "hash": p["precondition_hash"]}
            for p in prep_env["report"]["preconditions"]
        ]
        return intent_digest(healed_intent, preimages)

    def build_fresh_cache(self) -> None:
        """Create the on-demand index cache via the real reindex helper."""
        from docassist.read import reindex

        rebuilt = reindex(self.root, CORPUS)
        self.assertTrue(rebuilt["ok"], f"reindex must succeed: {rebuilt}")
        self.assertTrue(os.path.isfile(os.path.join(self.root, *CACHE_REL.split("/"))))

    def assert_posix_root_relative(self, env, changed):
        """Shared form assertions over ANY changed_paths value."""
        self.assertIsInstance(changed, list, env)
        for rel in changed:
            self.assertIsInstance(rel, str)
            self.assertNotIn("\\", rel)
            self.assertFalse(os.path.isabs(rel), rel)
            self.assertFalse(rel.startswith("./"), rel)
            self.assertNotIn("..", rel.split("/"), rel)

    def assert_applied_shape(self, env):
        """Minimal applied-envelope sanity (the legacy whole-shape checks stay
        in tests/test_apply.py; this only guards the fixtures themselves)."""
        self.assertTrue(env["ok"], f"apply failed: {env}")
        self.assertEqual(env["report"]["status"], "applied")
        self.assertEqual(env["corpus"], {"label": CORPUS, "root": self.root})


# ===========================================================================
# 1./2. Normal apply: changed_paths with and without a pre-existing cache
# ===========================================================================

class TestApplyChangedPathsNormalArm(TransportFixture):
    def test_normal_apply_without_cache_lists_doc_then_changelog_only(self):
        # Pre-state: no cache directory at all -> apply must NOT create it,
        # hence the cache rel path is NOT listed (refresh-only-if-exists).
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))
        env = self.do_apply()
        self.assert_applied_shape(env)
        self.assertIn("changed_paths", env,
                      "successful apply ok-envelope must carry changed_paths")
        changed = env["changed_paths"]
        self.assert_posix_root_relative(env, changed)
        self.assertEqual(changed, [DOC_REL, CHANGELOG_REL], env)
        # Consistency with the durable side effects and the cache gate answer.
        self.assertEqual(env["applied"]["cache"], "absent")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))
        self.assertTrue(os.path.isfile(self.default_changelog_path()))

    def test_normal_apply_with_existing_cache_appends_cache_rel_last(self):
        # Fresh cache built through the real reindex BEFORE apply: apply keeps
        # it fresh (D-S3-7/A refresh-only-if-exists) and the refreshed cache
        # rel path joins the manifest AFTER the changelog.
        self.build_fresh_cache()
        env = self.do_apply()
        self.assert_applied_shape(env)
        self.assertIn("changed_paths", env)
        changed = env["changed_paths"]
        self.assert_posix_root_relative(env, changed)
        self.assertEqual(changed, [DOC_REL, CHANGELOG_REL, CACHE_REL], env)
        self.assertEqual(env["applied"]["cache"], "refreshed")


# ===========================================================================
# 3. Heal arm: changelog completion lists ONLY the changelog
# ===========================================================================

class TestApplyChangedPathsHealArm(TransportFixture):
    def test_changelog_completed_lists_only_the_changelog_no_doc_path(self):
        # Replicates the S3c crash scenario (tests/test_integrity_s3c.py
        # ::TestIdempotentCompletion::_crash_state): real apply, delete the
        # whole changelog FILE (the post-rename-crash window), then re-apply
        # the SAME intent+digest recomputed against the stamped post-apply
        # bytes. The fix branch appends ONLY the record; the document is
        # never rewritten, so its rel path must be ABSENT from changed_paths.
        # The cache stays absent in this scenario (first apply never creates
        # it), so the manifest is exactly [changelog_rel].
        intent = self.intent(intent_id="intent-crash-demo")
        env1 = self.do_apply(intent)
        self.assert_applied_shape(env1)
        post_bytes = read(self.host_path())
        meta = post_bytes.splitlines()[1]
        self.assertIn("@version: 1", meta)
        self.assertIn("applied intent-crash-demo", meta)
        os.remove(self.default_changelog_path())

        healed = self.intent(intent_id="intent-crash-demo")
        healed["ops"][0]["precondition_hash"] = ref_hash_of(
            PARENT_L1_ID, post_bytes)
        digest = self.heal_digest_for(healed)
        env2 = self.do_apply(healed, digest=digest)
        self.assert_applied_shape(env2)
        self.assertEqual(env2["applied"]["fix"], "changelog-completed")
        self.assertEqual(env2["applied"]["cache"], "absent")
        self.assertIn("changed_paths", env2,
                      "heal-arm ok-envelope must carry changed_paths too")
        changed = env2["changed_paths"]
        self.assert_posix_root_relative(env2, changed)
        # KEY discriminator: no doc path (document untouched), changelog only.
        self.assertEqual(changed, [CHANGELOG_REL], env2)
        self.assertNotIn(DOC_REL, changed)
        # Document bytes really stayed put through the heal path.
        self.assertEqual(read(self.host_path()), post_bytes)


# ===========================================================================
# 4. prepare: changed_paths is always the empty list
# ===========================================================================

class TestPrepareChangedPathsEmpty(TransportFixture):
    def test_prepare_ok_envelope_carries_empty_changed_paths(self):
        from docassist.write import prepare

        env = prepare(self.root, CORPUS, self.intent())
        self.assertTrue(env["ok"], f"prepare failed: {env}")
        self.assertEqual(env["report"]["status"], "prepared")
        self.assertIn("changed_paths", env,
                      "prepare ok-envelope must carry changed_paths (symmetry)")
        self.assertEqual(env["changed_paths"], [], env)
        # Prepare wrote nothing anywhere: no changelog, no cache, no extras.
        self.assertFalse(os.path.exists(self.default_changelog_path()))
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))


# ===========================================================================
# 5. Error envelopes stay unchanged: NO changed_paths key on ok=false
# ===========================================================================

class TestErrorEnvelopesHaveNoChangedPaths(TransportFixture):
    def test_error_envelope_has_no_changed_paths_key(self):
        from docassist.write import apply as apply_fn, prepare

        dead = DEAD_TOKEN.replace("E-", "D-")  # well-formed D-id, resolves nowhere
        intent = self.intent(doc_id=dead)

        # Apply half: refusal via the ID_UNRESOLVED gate.
        env = apply_fn(self.root, CORPUS, intent, GOOD_HASH)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        self.assertNotIn("changed_paths", env,
                         "error envelopes must stay unchanged (no changed_paths)")
        # Strengthened (passes pre-S4a by design — it is the REGRESSION PIN
        # for 'error envelopes are UNCHANGED'): also guard every success-only
        # key stays absent from a refusal envelope.
        for success_only_key in ("report", "applied"):
            self.assertNotIn(success_only_key, env)

        # Prepare half: same contract on the other write-path entry point.
        env_p = prepare(self.root, CORPUS, intent)
        self.assertFalse(env_p["ok"])
        self.assertEqual(env_p["error"]["code"], "ID_UNRESOLVED")
        self.assertNotIn("changed_paths", env_p)
        self.assertNotIn("report", env_p)

        # Refusal wrote nothing, so there is nothing to manifest anyway.
        self.assertFalse(os.path.exists(self.default_changelog_path()))
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))


# ===========================================================================
# 6. Prose contract: docassist/README.md covers the call contract (§5)
# ===========================================================================

class TestCallContractReadme(unittest.TestCase):
    #: Each word pins a contract point: "prepare"/"apply" (the flow steps),
    #: "digest" (binding), "changed_paths" (commit-manifest key), "commit"
    #: (transport commit = ONE atomic commit BY THE CALLER), "operator"
    #: (actors table), "never commits" (docassist itself never calls git
    #: commit; git is only the read-only drift probe).
    REQUIRED_WORDS = ("prepare", "apply", "digest", "changed_paths",
                      "commit", "operator", "never commits")

    def test_readme_exists_and_covers_every_contract_word(self):
        self.assertTrue(os.path.isfile(README_PATH),
                        f"missing call-contract README: {README_PATH}")
        text = read(README_PATH).lower()
        for word in self.REQUIRED_WORDS:
            with self.subTest(word=word):
                self.assertIn(word.lower(), text,
                              f"README must mention '{word}' (call contract)")

    def test_write_module_points_at_the_readme(self):
        # Target-task §Goal 4: a module-level docstring note in
        # docassist/write.py points at README.
        import docassist.write as write_mod

        docstring = (write_mod.__doc__ or "").lower()
        self.assertIn("readme", docstring,
                      "docassist/write.py module docstring must reference the README")


if __name__ == "__main__":
    unittest.main()