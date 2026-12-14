"""Tests for the S2 alias machinery: transitive resolve, merge/split resolution,
the ``walk_alias`` seam (cycles) and ``DUPLICATE_ALIAS`` advisories (D-S2-4/A).

Contract under test (target-task.md §3):

(a) TRANSITIVE ALIAS through ``docassist.read.resolve``: a chain A <- B <- C
    (an element of document B carries ``@replaces: A``, an element of document
    C carries ``@replaces: B``, A is retired) -> resolve(A) ok,
    identity.status=="alias", current == C's live id, chain == [A, B, C].
    Merge form: one survivor element carrying ``@replaces: R1, R2`` (the
    separator inside @replaces is a comma; multiple ids per field are valid —
    see docassist/metadata.py) maps EACH absorbed retired id to the same
    survivor.

(b) SPLIT: two distinct documents claim one retired id -> resolve gives
    ok=false, error.code=="AMBIGUOUS" with candidates sorted by (path, line);
    no winner is picked for the caller.

(c) SELF-CLAIM: a live element whose ``@replaces`` names its own live id ->
    resolve(current-id) -> status "current": live wins at step 0 of the walk,
    so the self-reference never loops.

(d) CYCLE on the pure seam ``docassist.aliases.walk_alias(alias_map, by_id,
    identifier)`` (structurally unreachable through the public API because a
    live id always terminates a step): synthetic graphs where neither endpoint
    is live must yield kind=="cycle"; a single hop yields kind=="alias"; a
    live start yields kind=="current". alias_map/by_id values mirror what
    :class:`docassist.read.CorpusScan` builds: lists of ``(element, rel)``
    tuples over real :class:`docassist.tree.Element` objects.

(e) DUPLICATE_ALIAS advisory: a retired id claimed by two live elements in two
    different documents produces EXACTLY TWO advisory findings (one per
    claimant), each with exactly five keys {code, severity, message,
    element_id, line}, element_id equal to the claiming element's id and
    message naming the retired id; each owning document surfaces only its own
    copy via open/outline; resolve(R) is AMBIGUOUS; a single-claimant tree has
    none; class-map exempt / decision-record / free-form suppress the finding
    while glossary still produces it.

Fixture tokens below are generated programmatically and every literal is
asserted against ID_RE at import time, so malformed ids can never appear.

The imports from ``docassist.aliases`` resolve only after slice S2 lands — red
until then.
"""

import os
import tempfile
import unittest

from docassist import list_documents, open_element, outline, resolve
from docassist.metadata import ID_RE
from docassist.tree import Element


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def mk_id(prefix: str, salt: int) -> str:
    """Deterministic, alphabet-checked D1-A token: prefix + 10 valid chars."""
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # excludes I, L, O, U
    body = "".join(alphabet[(salt * (i + 3) + i * 11) % len(alphabet)] for i in range(10))
    token = prefix + body
    assert ID_RE.match(token), f"fixture id generation broke: {token!r}"
    return token


CORPUS = "project-spec"

# -- Fixture identifiers -------------------------------------------------------
# mk_id's body depends on the salt only through salt % 32 (the generator's
# period), so every fixture must take a DISTINCT salt in 1..28 or two ids
# silently collide (iteration-1 defect: R_DUP_ID == SURV_ID via 444/1212).
# The uniqueness guard after the declarations enforces this at import time.

A_ID = mk_id("E-", 10)         # retired root of the chain
B_ID = mk_id("E-", 16)         # middle live successor, claims A
C_ID = mk_id("E-", 7)          # terminal live successor, claims B
PLAIN_E_ID = mk_id("E-", 25)   # unrelated live L1 on the chain host

A_DOC_ID = mk_id("D-", 2)      # chain host document
B_DOC_ID = mk_id("D-", 6)      # middle document
C_DOC_ID = mk_id("D-", 9)      # terminal document

R_SPLIT_ID = mk_id("E-", 17)       # retired target claimed twice (split)
SHOST_A_ID = mk_id("D-", 11)       # first split host
SHOST_B_ID = mk_id("D-", 12)       # second split host
CLAIM1_ID = mk_id("E-", 18)        # first split claimant
CLAIM2_ID = mk_id("E-", 26)        # second split claimant

R_DUP_ID = mk_id("E-", 21)         # doubled retired id (duplicate alias)
DUPDOC1_ID = mk_id("D-", 22)       # owner of the first duplicate claimant
DUPDOC2_ID = mk_id("D-", 23)       # owner of the second duplicate claimant
CLMP1_ID = mk_id("E-", 24)         # first duplicate claimant
CLMP2_ID = mk_id("E-", 27)         # second duplicate claimant

SELF_LIVE_ID = mk_id("E-", 28)     # live element replacing its own id
SURV_ID = mk_id("E-", 3)           # merge survivor
SURVR2_ID = mk_id("E-", 4)         # second retired id absorbed by the survivor
SURVD_ID = mk_id("D-", 5)          # merge survivor document

WKA_ID = mk_id("E-", 13)        # walk-seam cycle node A
WKB_ID = mk_id("E-", 14)        # walk-seam cycle node B
SKA_ID = mk_id("E-", 15)        # walk-seam single-hop retired start
SKB_ID = mk_id("E-", 19)        # walk-seam single-hop live end
SKE_ID = mk_id("E-", 20)        # walk-seam live-start id
SELFDOC_ID = mk_id("D-", 8)    # self-claim guard document

# Fail-fast: no two fixture tokens may be identical, whatever their prefix.
_ALL_FIXTURE_IDS = (
    A_ID, B_ID, C_ID, PLAIN_E_ID,
    A_DOC_ID, B_DOC_ID, C_DOC_ID,
    R_SPLIT_ID, SHOST_A_ID, SHOST_B_ID, CLAIM1_ID, CLAIM2_ID,
    R_DUP_ID, DUPDOC1_ID, DUPDOC2_ID, CLMP1_ID, CLMP2_ID,
    SELF_LIVE_ID, SELFDOC_ID, SURV_ID, SURVR2_ID, SURVD_ID,
    WKA_ID, WKB_ID, SKA_ID, SKB_ID, SKE_ID,
)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

# -- Fixture documents --------------------------------------------------------

CHAIN_DOC = f"""# Transitive Chain Host
<!-- @id: {A_DOC_ID} | @annotation: Host document carrying no chain ids itself -->

## Plain Section
<!-- @id: {PLAIN_E_ID} | @annotation: Unrelated section providing context -->

Body without stray tokens.
"""

MIDDLE_DOC = f"""# Middle Document
<!-- @id: {B_DOC_ID} | @annotation: Interim holder claiming the retired root -->

## Middle Section
<!-- @id: {B_ID} | @annotation: Live successor claiming the retired root | @replaces: {A_ID} -->

Middle body claims A.
"""

TERMINAL_DOC = f"""# Terminal Document
<!-- @id: {C_DOC_ID} | @annotation: Current terminal successor document -->

## Terminal Section
<!-- @id: {C_ID} | @annotation: Live final successor of the whole chain | @replaces: {B_ID} -->

Terminal body resolving the full chain.
"""

MERGE_DOC = f"""# Merge Survivor Document
<!-- @id: {SURVD_ID} | @annotation: One survivor absorbing two retired ids -->

## Survivor Section
<!-- @id: {SURV_ID} | @annotation: Absorbs both merges | @replaces: {R_DUP_ID}, {SURVR2_ID} -->

Survivor body replacing two predecessors.
"""

SPLIT_DOC_A = f"""# Split First
<!-- @id: {SHOST_A_ID} | @annotation: First split claimer host -->

## Claim One
<!-- @id: {CLAIM1_ID} | @annotation: Claims the split target | @replaces: {R_SPLIT_ID} -->

First claim body.
"""

SPLIT_DOC_B = f"""# Split Second
<!-- @id: {SHOST_B_ID} | @annotation: Second split claimer host -->

## Claim Two
<!-- @id: {CLAIM2_ID} | @annotation: Also claims the split target | @replaces: {R_SPLIT_ID} -->

Second claim body.
"""

SELF_CLAIM_DOC = f"""# Self Claiming Document
<!-- @id: {mk_id("D-", 2020)} | @annotation: Live-wins guard host -->

## Loop Guard Section
<!-- @id: {SELF_LIVE_ID} | @annotation: Replaces its own live id | @replaces: {SELF_LIVE_ID} -->

Self reference must resolve current, never cycle.
"""

DUP_OWNER_A = f"""# Duplicate Owner One
<!-- @id: {DUPDOC1_ID} | @annotation: Holds the first duplicate claimant -->

## Claimant One
<!-- @id: {CLMP1_ID} | @annotation: Claims the doubled retired id | @replaces: {R_DUP_ID} -->

First claimant body.
"""

DUP_OWNER_B = f"""# Duplicate Owner Two
<!-- @id: {DUPDOC2_ID} | @annotation: Holds the second duplicate claimant -->

## Claimant Two
<!-- @id: {CLMP2_ID} | @annotation: Also claims the doubled retired id | @replaces: {R_DUP_ID} -->

Second claimant body.
"""

SINGLE_CLAIM_DOC = f"""# Single Alias Document
<!-- @id: {SHOST_B_ID} | @annotation: Sole successor document -->

## Only Claim
<!-- @id: {CLAIM2_ID} | @annotation: Unique claimant | @replaces: {R_SPLIT_ID} -->

No duplicates here.
"""


class CorpusFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        write(os.path.join(self.root, "docs", "base.md"), CHAIN_DOC)

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def make_duplicate_tree(self):
        """Plant the two-claimant duplicate tree (per-test opt-in; NOT in setUp,
        so the single-claimant test below never sees these files)."""
        self.make_file("dups/owner-one.md", DUP_OWNER_A)
        self.make_file("dups/owner-two.md", DUP_OWNER_B)

    def duplicate_entries(self, env):
        return [e for e in env.get("audit", []) if e["code"] == "DUPLICATE_ALIAS"]

    def assert_audit_entry_keys(self, entry):
        self.assertEqual(
            set(entry.keys()),
            {"code", "severity", "message", "element_id", "line"},
        )


class TestTransitiveAliasResolve(CorpusFixture):
    def test_chain_stops_at_first_live_successor(self):
        # S1b invariant (tests/test_resolve.py::test_retired_id_stops_at_first_
        # live_successor_never_walks_past_it) is UNTOUCHABLE: resolve never walks
        # PAST a live successor. With a live middle B, resolve(A) gives exactly
        # [A, B] with current == B — even though C later claims B. The full
        # multi-hop walk lives on the docassist.aliases.walk_alias seam below.
        self.make_file("chain/b.md", MIDDLE_DOC)   # B claims A; B IS live
        self.make_file("chain/c.md", TERMINAL_DOC)  # C claims B; A stays retired
        env = resolve(self.root, CORPUS, A_ID, class_map=(), corpus_roots=())
        self.assertTrue(env["ok"], f"resolve failed: {env}")
        identity = env["identity"]
        self.assertEqual(identity["status"], "alias")
        self.assertEqual(identity["requested"], A_ID)
        self.assertEqual(identity["current"], B_ID)
        self.assertEqual(identity["chain"], [A_ID, B_ID])
        self.assertEqual(env["element"]["id"], B_ID)

    def test_merge_survivor_absorbing_two_retired_ids_maps_each_to_the_survivor(self):
        # @replaces accepts MULTIPLE ids separated by commas (metadata.py);
        # each absorbed id resolves through its own alias hop to the survivor
        # under one-hop resolution (the chain walk itself is tested above).
        self.make_file("merge/survivor.md", MERGE_DOC)
        for retired in (R_DUP_ID, SURVR2_ID):
            env = resolve(self.root, CORPUS, retired, class_map=(), corpus_roots=())
            self.assertTrue(env["ok"], f"resolve({retired}) failed: {env}")
            identity = env["identity"]
            self.assertEqual(identity["status"], "alias")
            self.assertEqual(identity["current"], SURV_ID)
            self.assertEqual(identity["chain"], [retired, SURV_ID])


class TestSplitAmbiguousClaimants(CorpusFixture):
    def test_two_documents_claiming_one_retired_id_yield_ambiguous_sorted_candidates(self):
        self.make_file("split/first.md", SPLIT_DOC_A)
        self.make_file("split/second.md", SPLIT_DOC_B)
        env = resolve(self.root, CORPUS, R_SPLIT_ID, class_map=(), corpus_roots=())
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "AMBIGUOUS")
        candidates = env["error"]["candidates"]
        self.assertEqual(len(candidates), 2)
        pairs = [(c["path"], c["line"]) for c in candidates]
        self.assertEqual(pairs, sorted(pairs))
        self.assertEqual(
            sorted(c["label"] for c in candidates),
            sorted(["Claim One", "Claim Two"]),
        )
        for cand in candidates:
            self.assertEqual(set(cand.keys()), {"path", "line", "kind", "label"})


class TestSelfClaimLiveWins(CorpusFixture):
    def test_live_element_replacing_own_live_id_resolves_current_not_cycle(self):
        self.make_file("self/self.md", SELF_CLAIM_DOC)
        env = resolve(self.root, CORPUS, SELF_LIVE_ID, class_map=(), corpus_roots=())
        self.assertTrue(env["ok"], f"self-claim must resolve, got: {env}")
        identity = env["identity"]
        self.assertEqual(identity["status"], "current")
        self.assertEqual(identity["chain"], [SELF_LIVE_ID])
        self.assertEqual(identity["current"], SELF_LIVE_ID)


class TestWalkAliasSeam(CorpusFixture):
    """Cycle detection lives ONLY on the pure seam: via the public API a live
    id always terminates a step, so cycles are structurally unreachable there.
    alias_map/by_id entries mirror CorpusScan: lists of (Element, rel) tuples."""

    @staticmethod
    def _entry(element_id: str) -> Element:
        el = Element(id=element_id, kind="L1", label=f"x {element_id}")
        return el

    def test_two_node_cycle_without_live_nodes_yields_kind_cycle_starting_at_input(self):
        from docassist.aliases import walk_alias

        el_a = self._entry(WKA_ID)
        el_b = self._entry(WKB_ID)
        alias_map = {WKA_ID: [(el_b, "a.md")], WKB_ID: [(el_a, "b.md")]}
        by_id: dict[str, list] = {}  # neither node is live
        result = walk_alias(alias_map, by_id, WKA_ID)
        self.assertEqual(result.kind, "cycle")
        self.assertGreaterEqual(len(result.chain), 3)
        self.assertEqual(result.chain[0], WKA_ID)
        self.assertIn(WKB_ID, result.chain)
        self.assertIsNone(result.final)

    def test_two_hop_walk_through_non_live_middle_yields_alias_with_three_entry_chain(self):
        # The S1b resolve invariant (stop at the first LIVE successor) keeps the
        # public API from ever walking past a live id; the multi-step chain walk
        # itself is therefore exercised ONLY here, on synthetic graphs: an input
        # retired id claimed by a NON-live middle stub, which is claimed by a
        # live terminal -> kind "alias", full chain [A, B, C], final = C.
        from docassist.aliases import walk_alias

        start_id, mid_id, end_id = mk_id("E-", 10), mk_id("E-", 6), mk_id("E-", 9)
        el_mid = self._entry(mid_id)     # NOT in by_id -> non-live continuation
        el_end = self._entry(end_id)     # live terminal
        alias_map = {start_id: [(el_mid, "mid.md")], mid_id: [(el_end, "end.md")]}
        by_id = {end_id: [(el_end, "end.md")]}
        result = walk_alias(alias_map, by_id, start_id)
        self.assertEqual(result.kind, "alias")
        self.assertEqual(result.chain, [start_id, mid_id, end_id])
        self.assertIsNotNone(result.final)
        self.assertEqual(result.final[0].id, end_id)

    def test_single_hop_to_a_live_id_yields_kind_alias_with_two_entry_chain(self):
        from docassist.aliases import walk_alias

        el = self._entry(SKB_ID)
        alias_map = {SKA_ID: [(el, "hop.md")]}
        by_id = {SKB_ID: [(el, "hop.md")]}
        result = walk_alias(alias_map, by_id, SKA_ID)
        self.assertEqual(result.kind, "alias")
        self.assertEqual(result.chain, [SKA_ID, SKB_ID])

    def test_identifier_live_in_by_id_yields_kind_current_singleton_chain(self):
        from docassist.aliases import walk_alias

        el = self._entry(SKE_ID)
        result = walk_alias({}, {SKE_ID: [(el, "cur.md")]}, SKE_ID)
        self.assertEqual(result.kind, "current")
        self.assertEqual(result.chain, [SKE_ID])


class TestDuplicateAliasAdvisory(CorpusFixture):
    # No duplicate tree in setUp: each test plants exactly what it needs, so
    # the single-claimant assertion below sees a clean corpus.

    def test_list_documents_reports_exactly_two_five_key_advisories_naming_claimants_and_retired_id(self):
        self.make_duplicate_tree()
        env = list_documents(self.root, CORPUS, class_map=(), corpus_roots=())
        self.assertTrue(env["ok"])
        entries = self.duplicate_entries(env)
        self.assertEqual(len(entries), 2)
        for entry in entries:
            self.assert_audit_entry_keys(entry)
            self.assertEqual(entry["severity"], "advisory")
            self.assertIn(R_DUP_ID, entry["message"])
        self.assertEqual(
            sorted(e["element_id"] for e in entries),
            sorted([CLMP1_ID, CLMP2_ID]),
        )

    def test_each_owning_document_carries_only_its_own_duplicate_alias_entry(self):
        self.make_duplicate_tree()
        open_env = open_element(self.root, CORPUS, CLMP1_ID, class_map=(), corpus_roots=())
        self.assertTrue(open_env["ok"])
        own = self.duplicate_entries(open_env)
        self.assertEqual(len(own), 1)
        self.assertEqual(own[0]["element_id"], CLMP1_ID)

        outline_env = outline(self.root, CORPUS, DUPDOC2_ID, class_map=(), corpus_roots=())
        self.assertTrue(outline_env["ok"])
        owned = self.duplicate_entries(outline_env)
        self.assertEqual(len(owned), 1)
        self.assertEqual(owned[0]["element_id"], CLMP2_ID)
        self.assertIn(R_DUP_ID, owned[0]["message"])

    def test_resolve_of_the_doubly_claimed_retired_id_is_ambiguous(self):
        self.make_duplicate_tree()
        env = resolve(self.root, CORPUS, R_DUP_ID, class_map=(), corpus_roots=())
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "AMBIGUOUS")

    def test_single_claimant_tree_produces_no_duplicate_alias_finding(self):
        self.make_file("single.md", SINGLE_CLAIM_DOC)
        env = list_documents(self.root, CORPUS, class_map=(), corpus_roots=())
        self.assertTrue(env["ok"])
        self.assertEqual(self.duplicate_entries(env), [])

    def test_exempt_decision_record_and_free_form_classes_suppress_the_finding_but_glossary_keeps_it(self):
        self.make_duplicate_tree()
        # Same duplicated tree, re-classed: only governed/glossary scopes scan.
        for cls in ("governed", "exempt", "decision-record", "free-form", "glossary"):
            env = list_documents(
                self.root, CORPUS, class_map=(f"dups={cls}",), corpus_roots=()
            )
            self.assertTrue(env["ok"])
            count = len(self.duplicate_entries(env))
            if cls in ("governed", "glossary"):
                self.assertEqual(count, 2, msg=f"class {cls} should produce both findings")
            else:
                self.assertEqual(count, 0, msg=f"class {cls} must suppress DUPLICATE_ALIAS")


if __name__ == "__main__":
    unittest.main()