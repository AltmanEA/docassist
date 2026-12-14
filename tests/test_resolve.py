"""Tests for resolve(root, corpus, identifier) — alias chain resolution (S1b).

Contract (target-task.md §3):

- live ID → status "current", chain [id], element has NO body key;
- single @replaces successor → status "alias" with full chain;
- transitive chains A→B→C followed correctly;
- retired without successor → ID_UNRESOLVED;
- two claimants of same retired ID → AMBIGUOUS (no SPLIT code);
- doc is the owning document; audit = owning document's findings.
"""

import json
import os
import tempfile
import unittest

from docassist import resolve


class ResolveFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.corpus = "project-spec"

    def make_file(self, rel_path: str, content: str) -> None:
        full = os.path.join(self.root, *rel_path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)

    def assert_base_envelope(self, env):
        self.assertTrue(env["ok"])
        self.assertEqual(env["corpus"]["label"], self.corpus)
        self.assertEqual(env["corpus"]["root"], self.root)
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertIsInstance(env.get("audit"), list)

    def assert_audit_entry_keys(self, entry):
        self.assertEqual(
            set(entry.keys()),
            {"code", "severity", "message", "element_id", "line"},
        )


# Test documents with ALL verified Crockford Base32 IDs
LIVE_ID_DOC = """# Live Identifier Test
<!-- @id: D-RY21DQ52XS | @annotation: Current valid id -->

Normal content here.
"""

ALIAS_CHAIN_SIMPLE = """# Simple Alias Chain
<!-- @id: D-G8S1TDBCD9 | @annotation: Has replaced old ids | @version: 1.0.0 -->

## First Section
<!-- @id: E-VS2SZVS47K | @annotation: Scope area | @replaces: E-BYHY4A6ZYK -->

Content that used to be under a different identifier.
"""

RETIRED_NO_SUCCESSOR = """# Retired Without Successor
<!-- @id: D-TEVZ9A89S7 | @annotation: Old doc no replacement -->

Old documentation gone missing.
"""

MULTI_CLAIMANT = """# Multiple Claimants
<!-- @id: D-QPQR9VNS46 | @annotation: Multiple elements claim same retired id -->

## One Replacement
<!-- @id: E-WCFSWQHWFK | @annotation: Claims E-XAAZQ4Y4VG | @replaces: E-XAAZQ4Y4VG -->

One claims this.

## Two Replacement
<!-- @id: E-CX5B5QZK32 | @annotation: Also claims E-XAAZQ4Y4VG | @replaces: E-XAAZQ4Y4VG -->

Two also claims it.
"""


class TestResolveCurrentId(ResolveFixture):
    def test_live_id_returns_status_current_chain_singleton(self):
        self.make_file("live.md", LIVE_ID_DOC)

        env = resolve(self.root, self.corpus, "D-RY21DQ52XS")
        self.assert_base_envelope(env)

        identity = env["identity"]
        self.assertEqual(identity["status"], "current")
        self.assertEqual(identity["chain"], ["D-RY21DQ52XS"])
        self.assertEqual(identity["kind"], "document")

        # Element should NOT have 'body' key (resolve answers identity not content)
        elem = env["element"]
        self.assertNotIn("body", elem)

        # Should carry annotation, paragraph_count, ancestors
        self.assertIn("annotation", elem)
        self.assertIn("paragraph_count", elem)
        self.assertIn("ancestors", elem)

    def test_element_has_no_body_key_on_success(self):
        self.make_file("check.md", LIVE_ID_DOC)

        env = resolve(self.root, self.corpus, "D-RY21DQ52XS")
        self.assert_base_envelope(env)

        self.assertNotIn("body", env["element"])

    def test_json_serializable_output(self):
        self.make_file("serial.md", LIVE_ID_DOC)
        env = resolve(self.root, self.corpus, "D-RY21DQ52XS")

        serialized = json.dumps(env)
        deserialized = json.loads(serialized)
        self.assertEqual(deserialized, env)


class TestResolveSingleSuccessorAlias(ResolveFixture):
    def test_single_replaces_maps_to_alias_with_full_chain(self):
        self.make_file("single.md", ALIAS_CHAIN_SIMPLE)

        # Resolve the OLD id -> should map to NEW id via @replaces
        env = resolve(self.root, self.corpus, "E-BYHY4A6ZYK")
        self.assert_base_envelope(env)

        identity = env["identity"]
        self.assertEqual(identity["status"], "alias")
        # Chain from requested old id to current new id
        self.assertEqual(identity["chain"], ["E-BYHY4A6ZYK", "E-VS2SZVS47K"])
        self.assertEqual(identity["kind"], "L1")

        # Doc block should point to owner of the resolved element
        doc = env["doc"]
        self.assertIsNotNone(doc)
        self.assertEqual(doc["id"], "D-G8S1TDBCD9")

    def test_audit_carries_resolved_documents_findings(self):
        # Create a doc with MISSING_ID issues to verify audit surfaces
        self.make_file(
            "issues.md",
            """# Audit Test
<!-- @annotation: Missing id on document but exists on sections -->

Intro text.

## Good Section
<!-- @id: E-S11VRW19Q9 | @annotation: Has proper metadata -->

Good section body.

## Bad Section No Ids
Bad section missing both id and annotation.
""",
        )

        env = resolve(self.root, self.corpus, "E-S11VRW19Q9")
        self.assert_base_envelope(env)

        codes = [e["code"] for e in env["audit"]]
        self.assertIn("MISSING_ID", codes)  # document itself lacks id
        for entry in env["audit"]:
            self.assert_audit_entry_keys(entry)


class TestResolveAliasSemantics(ResolveFixture):
    def test_live_id_claimed_by_another_element_resolves_to_itself(self):
        self.make_file(
            "live_redirect.md",
            """# Live Redirect Test
<!-- @id: D-TN5YTT11QK | @annotation: Tests live ID never redirected -->

## Alpha
<!-- @id: E-BJ5EJZGJMV | @annotation: First element | @replaces: E-NHMWN4BMK2 -->

Alpha content.

## Beta
<!-- @id: E-A8MA1BDK13 | @annotation: Second element claims Alpha's live ID | @replaces: E-BJ5EJZGJMV -->

Beta tries to claim Alpha as retired, but Alpha is still live.
""",
        )

        # Resolve Alpha (which is live) - must return itself, NOT Beta
        env = resolve(self.root, self.corpus, "E-BJ5EJZGJMV")
        self.assert_base_envelope(env)

        identity = env["identity"]
        self.assertEqual(identity["status"], "current")
        self.assertEqual(identity["chain"], ["E-BJ5EJZGJMV"])
        self.assertEqual(identity["current"], "E-BJ5EJZGJMV")
        
        element = env["element"]
        self.assertEqual(element["id"], "E-BJ5EJZGJMV")

    def test_replaces_comma_list_maps_each_retired_id_to_the_same_successor(self):
        self.make_file(
            "multi_replaces.md",
            """# Multi Replaces Document
<!-- @id: D-F22GP00JC4 | @annotation: One successor replaces many -->

## Successor
<!-- @id: E-YSFSY8ZJY7 | @annotation: Claims both old IDs | @replaces: E-C06YPCGEEF, E-JZJPFYQN1J -->

Successor element that replaced two previous elements.
""",
        )

        # Resolve first retired ID → should map to successor
        env1 = resolve(self.root, self.corpus, "E-C06YPCGEEF")
        self.assert_base_envelope(env1)
        
        identity1 = env1["identity"]
        self.assertEqual(identity1["status"], "alias")
        self.assertEqual(identity1["chain"], ["E-C06YPCGEEF", "E-YSFSY8ZJY7"])
        self.assertEqual(identity1["current"], "E-YSFSY8ZJY7")
        
        element1 = env1["element"]
        self.assertEqual(element1["id"], "E-YSFSY8ZJY7")
        self.assertNotIn("body", element1)

        # Resolve second retired ID → also maps to same successor
        env2 = resolve(self.root, self.corpus, "E-JZJPFYQN1J")
        self.assert_base_envelope(env2)
        
        identity2 = env2["identity"]
        self.assertEqual(identity2["status"], "alias")
        self.assertEqual(identity2["chain"], ["E-JZJPFYQN1J", "E-YSFSY8ZJY7"])
        self.assertEqual(identity2["current"], "E-YSFSY8ZJY7")
        
        element2 = env2["element"]
        self.assertEqual(element2["id"], "E-YSFSY8ZJY7")
        self.assertNotIn("body", element2)

    def test_retired_id_stops_at_first_live_successor_never_walks_past_it(self):
        self.make_file(
            "stop_at_live.md",
            """# Stop At First Live
<!-- @id: D-HQ1P7WBP0R | @annotation: Guards one-hop walk rule -->

## Middle
<!-- @id: E-YWDPWSXZEP | @annotation: First live successor | @replaces: E-PS588KH33V -->

Middle body.

## Later
<!-- @id: E-SAP9NBS5VF | @annotation: Claims the middle element | @replaces: E-YWDPWSXZEP -->

Later body.
""",
        )

        # A is retired (claimed by B); B is LIVE but also claimed by C.
        # The walk must stop at B — never walk through a live successor.
        env = resolve(self.root, self.corpus, "E-PS588KH33V")
        self.assert_base_envelope(env)

        identity = env["identity"]
        self.assertEqual(identity["status"], "alias")
        self.assertEqual(identity["current"], "E-YWDPWSXZEP")  # first live successor, NOT C
        self.assertEqual(identity["chain"], ["E-PS588KH33V", "E-YWDPWSXZEP"])  # exactly two entries
        self.assertEqual(identity["kind"], "L1")

        element = env["element"]
        self.assertEqual(element["id"], "E-YWDPWSXZEP")


class TestResolveRetiredWithoutSuccessor(ResolveFixture):
    def test_retired_without_any_successor_is_unresolved(self):
        self.make_file("retired.md", RETIRED_NO_SUCCESSOR)

        # Ask about some completely unknown ID that isn't claimed anywhere
        env = resolve(self.root, self.corpus, "E-A84XWEX3ED")
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")

        msg = env["error"]["message"]
        # Assert message contains the requested identifier and root (not literal phrases)
        self.assertIn("E-A84XWEX3ED", msg)
        self.assertIn(self.root, msg)
        # Message must state 'retired without successor'
        self.assertIn("retired without successor", msg.lower())

        self.assertNotIn("candidates", env["error"])
        self.assertEqual(env["audit"], [])


class TestResolveAmbiguousClaimants(ResolveFixture):
    def test_two_claimants_of_same_retired_id_return_ambiguous(self):
        self.make_file("multi.md", MULTI_CLAIMANT)

        env = resolve(self.root, self.corpus, "E-XAAZQ4Y4VG")
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "AMBIGUOUS")

        candidates = env["error"]["candidates"]
        self.assertEqual(len(candidates), 2)

        # Sort order must be deterministic
        paths_lines = [(c["path"], c["line"]) for c in candidates]
        self.assertEqual(paths_lines, sorted(paths_lines))

        # Each candidate has required keys
        for cand in candidates:
            self.assertEqual(set(cand.keys()), {"path", "line", "kind", "label"})

        # Must NOT use SPLIT code (forbidden in this slice)
        codes_seen = {c.get("code") for c in candidates if isinstance(c, dict)}
        self.assertNotIn("SPLIT", codes_seen)

    def test_error_message_lists_both_claims_not_picks_winner(self):
        self.make_file("multi2.md", MULTI_CLAIMANT.replace("E-XAAZQ4Y4VG", "E-2Q4Y7VJ3KP"))

        env = resolve(self.root, self.corpus, "E-2Q4Y7VJ3KP")
        self.assertFalse(env["ok"])

        err = env["error"]
        self.assertEqual(err["code"], "AMBIGUOUS")
        # Message contains the requested identifier (assert code instead of literal phrase)
        self.assertIn("E-2Q4Y7VJ3KP", err["message"])

        # Candidates must show multiple entries
        self.assertGreater(len(err["candidates"]), 1)


class TestResolveErrorCases(ResolveFixture):
    def test_invalid_format_returns_id_unresolved_no_scan(self):
        invalid_ids = ["bad-format", "", "D-invalid-length", "E-IIIIIIIIII"]
        for bad in invalid_ids:
            with self.subTest(bad=bad):
                env = resolve(self.root, self.corpus, bad)
                self.assertFalse(env["ok"])
                self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
                self.assertNotIn("candidates", env["error"])
                self.assertEqual(env["audit"], [])

    def test_doc_is_owner_of_resolved_element(self):
        self.make_file(
            "ownership.md",
            """# Owner Test Doc
<!-- @id: D-QPQR9VNS46 | @annotation: Parent container -->

## Child Section
<!-- @id: E-7368SSPA5X | @annotation: Belongs to parent -->

Child content proving ownership linkage.
""",
        )

        env = resolve(self.root, self.corpus, "E-7368SSPA5X")
        self.assert_base_envelope(env)

        # Both identity.kind and doc.id should relate properly
        identity_kind = env["identity"]["kind"]
        doc_id = env["doc"]["id"]
        
        self.assertEqual(identity_kind, "L1")
        self.assertIsNotNone(doc_id)
        self.assertTrue(doc_id.startswith("D-"))

    def test_deterministic_repeated_calls_identical_results(self):
        self.make_file("stable.md", LIVE_ID_DOC)
        first = resolve(self.root, self.corpus, "D-RY21DQ52XS")
        second = resolve(self.root, self.corpus, "D-RY21DQ52XS")
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()