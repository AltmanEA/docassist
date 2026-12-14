"""Tests for the S2 identifier minter ``docassist.mint.mint_id`` (decision D-S2-1 = A).

Contract under test (target-task.md §1):

- ``mint_id(kind, taken)`` returns ``prefix + 10 uppercase Crockford Base32
  characters``, prefix ``D-`` for ``kind="doc"`` and ``E-`` for ``kind="element"``;
  the token matches ``^[DE]-[0-9A-HJKMNP-TV-Z]{10}$`` (alphabet excludes I/L/O/U);
- any *kind* outside ``{"doc", "element"}`` raises ``ValueError``;
- anti-collision: the result never intersects *taken* (re-mint on collision), so
  N successive mints over a growing *taken* set are pairwise distinct;
- uniqueness is guaranteed only within one scan (global collisions are the
  accepted D1-A risk); tests here only exercise the local guarantee.

The import below resolves only after ``docassist/mint.py`` lands — red until then.
"""

import re
import unittest

from docassist.mint import mint_id

TOKEN_RE = re.compile(r"^[DE]-[0-9A-HJKMNP-TV-Z]{10}$")


class TestMintIdFormat(unittest.TestCase):
    def test_doc_kind_prefix_is_D_and_matches_crockford_pattern(self):
        token = mint_id("doc", set())
        self.assertRegex(token, TOKEN_RE)
        self.assertTrue(token.startswith("D-"))

    def test_element_kind_prefix_is_E_and_matches_crockford_pattern(self):
        token = mint_id("element", set())
        self.assertRegex(token, TOKEN_RE)
        self.assertTrue(token.startswith("E-"))

    def test_suffix_uses_only_uppercase_crockford_alphabet_no_iloU(self):
        alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
        for _ in range(64):
            token = mint_id("element", set())
            suffix = token[2:]
            self.assertEqual(len(suffix), 10)
            self.assertTrue(all(ch in alphabet for ch in suffix))
            for forbidden in ("I", "L", "O", "U"):
                self.assertNotIn(forbidden, suffix)

    def test_empty_taken_set_still_yields_a_valid_token(self):
        # Degenerate input must not crash nor skip validation.
        token = mint_id("doc", frozenset())
        self.assertRegex(token, TOKEN_RE)


class TestMintIdKindValidation(unittest.TestCase):
    def test_invalid_kind_raises_value_error(self):
        for bad in ("bogus", "document", "ELEMENT", "Doc", "", "d"):
            with self.assertRaises(ValueError, msg=f"kind={bad!r}"):
                mint_id(bad, set())


class TestMintIdAntiCollision(unittest.TestCase):
    def test_result_never_intersects_taken(self):
        taken = {f"D-BBBBBBBBBB", f"E-KKKKKKKKKK"}
        for prefix_kind in ("doc", "element"):
            token = mint_id(prefix_kind, taken)
            self.assertNotIn(token, taken)
            self.assertRegex(token, TOKEN_RE)

    def test_many_mints_over_growing_taken_are_pairwise_distinct(self):
        # Simulates minting against a full current scan: every previously handed
        # out ID stays in `taken`, yet each new token must still come out fresh.
        taken: set[str] = set()
        seen: set[str] = set()
        for i in range(500):
            token = mint_id("doc" if i % 2 == 0 else "element", taken)
            self.assertRegex(token, TOKEN_RE)
            self.assertNotIn(token, taken)
            self.assertNotIn(token, seen)
            taken.add(token)
            seen.add(token)
        self.assertEqual(len(seen), 500)

    def test_pre_minted_ids_as_full_taken_still_yield_disjoint_result(self):
        # Explicit acceptance criterion: mint_id with taken = ALL previously
        # issued IDs must return something outside that set.
        prior = {"D-QN9J6Y7C9B", "E-VS2SZVS47K", "E-XAAZQ4Y4VG"}
        token = mint_id("doc", prior)
        self.assertRegex(token, TOKEN_RE)
        self.assertNotIn(token, prior)


if __name__ == "__main__":
    unittest.main()