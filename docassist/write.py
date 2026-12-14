"""Write path of the documentation assistant — slice S3a: ``prepare``.

``prepare`` is the READ-ONLY half of the planned write workflow (target-task.md
§Prepare behavior steps 1–10): it validates an element-intent, resolves every
target by exact id against the SOURCE files, recomputes every per-op
``precondition_hash`` (D-S3-3), checks ``annotation_reviewed`` and returns a
change report plus ``intent_digest`` — writing NOTHING anywhere (no corpus
file, no cache directory, even on failing paths; the cache gate here only
CHECKS freshness through the same read-only helper reads use).

Envelope contract follows :mod:`docassist.read`: every answer carries
``corpus``/``index``/``audit``; failures carry ``error = {code, message}``.
Success carries ``report`` with EXACTLY ``{report_id, corpus, doc_id,
doc_version_before, doc_version_after, elements, summary_lines, audit,
preconditions, intent_digest, status}`` and ``status == "prepared"``; top-level
``audit`` mirrors ``report.audit.findings`` and every entry keeps exactly the
five keys ``(code, severity, message, element_id, line)``.

Audit scope is the TARGET document ONLY (step 9): its parse findings, then its
advisory reference (S1c) and duplicate-alias (S2) findings; ``unaddressed``
lists codes prepare cannot address (advisory, never blocking). A broken
metadata line in the target document's file makes its ``@id`` unresolvable, so
its PARSE_ERROR finding pre-empts ID_UNRESOLVED for that very ``doc_id``
(orchestrator decision 4). Foreign documents' findings are never included.

Slice S3b will extend this module with the actual apply step; nothing here
mutates any state.
"""

from __future__ import annotations

from .aliases import walk_alias
from .intent import intent_digest, mint_report_id, subtree_hash, validate_intent
from .read import (
    _audit_entry,
    _candidate,
    _check_freshness,
    _error_envelope,
    _invalid_class_map_envelope,
    _parse_s1c_args,
    _reference_findings_with_dupes_for_doc,
    scan_corpus,
)

#: Cap of human-readable lines in a change report (contract: <= 7).
SUMMARY_LINE_CAP = 7


def _element_entry(op: dict, element=None, owning_rel: str | None = None) -> dict:
    """One ``elements[]`` entry of the report for one op.

    Keys come from the allowed set ``{id, kind, label, annotation_before?,
    annotation_after?, change_kind, one_line}``; not-applicable annotation
    fields are omitted (mint entries carry null id/kind because the new
    element has no identity yet — S3a never creates anything).
    """
    kind = op["op"]
    entry: dict = {"change_kind": kind}
    if kind == "mint":
        entry["id"] = None
        entry["kind"] = None
        entry["label"] = op.get("label")
        entry["annotation_after"] = op.get("annotation")
        entry["one_line"] = op.get("rationale") or "mints a new element"
        return entry

    entry["id"] = element.id
    entry["kind"] = element.kind
    if kind == "rename_label":
        entry["label"] = op.get("label", element.label)
    else:
        entry["label"] = element.label
    if element.annotation is not None:
        entry["annotation_before"] = element.annotation
    after = op.get("annotation", element.annotation)
    if after is not None:
        entry["annotation_after"] = after
    entry["one_line"] = op.get("rationale") or f"{kind} on element '{element.label}'"
    return entry


def _summary_line(op: dict, element=None) -> str:
    """One human-readable line describing what the op would do."""
    kind = op["op"]
    rationale = op.get("rationale") or ""
    if kind == "mint":
        return f"mint a new section ({op.get('label', '')}) — {rationale}".rstrip()
    subject = f"'{element.label}'" if element is not None and element.label else (
        f"'{op['target'].get('element_id')}'"
    )
    verb = {
        "replace_body": "replace the body of",
        "replace_annotation": "replace the annotation of",
        "rename_label": "rename",
        "delete": "delete",
        "insert_after": "insert after",
    }[kind]
    head = f"{verb} {subject}"
    return f"{head} — {rationale}".rstrip(" ")


def prepare(root: str, corpus: str, intent: dict, *, class_map=(),
            corpus_roots=(), changelog=None) -> dict:
    """Read-only change preparation: envelope ``ok=true`` + change report.

    *intent* is the parsed JSON payload of an element-intent (CLI loads it
    from ``--intent <path>``); *changelog* names the exempt per-corpus
    markdown document of D-S3-1/A (default ``<root>/CHANGELOGS/<corpus>.md``)
    — S3a only accepts it: the default scan already skips such a document
    (no H1-less-id crash) and foreign-class findings stay out of the report.

    Steps in order: schema validation → OUT_OF_CORPUS → index-freshness gate →
    doc resolution (PARSE_ERROR of the target file first) → base_version check
    → per-op target resolution + precondition re-check + review check →
    report assembly with the target-document-only audit. NEVER writes.
    """
    # Step 1. Intent schema: any violation -> MALFORMED_INTENT naming the first
    # violated rule path. validate_intent never rejects annotation_reviewed=false
    # (the field's presence/type ARE checked); the semantic review gate below
    # carries its own code ANNOTATION_UNREVIEWED, not malformedness.
    violations = validate_intent(intent)
    if violations:
        path, reason = violations[0]
        return _error_envelope(
            root, corpus, "MALFORMED_INTENT",
            f"Intent violates the element-intent schema at '{path}': {reason}",
        )

    # The review gate itself: every op touching annotation/label must carry
    # annotation_reviewed=true. Checked BEFORE anything resolves so an
    # unreviewed annotation op fails with its dedicated code even when the
    # rest of the corpus would reject the intent anyway.
    for index, op in enumerate(intent["ops"]):
        if op.get("op") in ("replace_annotation", "rename_label", "mint") \
                and op.get("annotation_reviewed") is False:
            return _error_envelope(
                root, corpus, "ANNOTATION_UNREVIEWED",
                f"Op ops[{index}] of kind '{op['op']}' touches annotation/label "
                "but annotation_reviewed is false; confirm the annotation "
                "review before preparing",
            )

    # Step 2. Scan corpus; nonexistent root keeps OUT_OF_CORPUS priority, then
    # the cache gate runs exactly like the read operations.
    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)
    stale = _check_freshness(root, corpus)
    if stale is not None:
        return stale

    # The S1c class map / foreign roots feed the advisory findings ONLY (step
    # 9); a malformed map entry is an envelope error like in every read op.
    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        return _invalid_class_map_envelope(root, corpus, foreign_or_error["message"])

    # Step 3./decision 4. Resolve doc_id to exactly ONE live document. A
    # malformed metadata line in the target file kills its @id, so a PARSE_ERROR
    # finding of a parsed document that NAMES the id (or whose file is
    # unreadable) pre-empts ID_UNRESOLVED for that very ``doc_id``
    # (orchestrator decision 4).
    doc_id = intent["doc_id"]
    matches = [(rel, result) for rel, result in scan.documents
               if result.document is not None and result.document.id == doc_id]
    if not matches:
        blocking = [f for rel, result in scan.documents for f in result.findings
                    if f.code == "PARSE_ERROR"]
        if blocking:
            return _error_envelope(
                root, corpus, "PARSE_ERROR",
                f"A file under root '{root}' carries a malformed metadata line "
                f"({blocking[0].message}); identifier '{doc_id}' does not "
                "resolve anywhere in the corpus and cannot be prepared",
            )
        return _error_envelope(
            root, corpus, "ID_UNRESOLVED",
            f"No document with identifier '{doc_id}' found under root '{root}' "
            "(exact-id resolution only; never a best-match)",
        )
    if len(matches) > 1:
        # Decision point 5 tolerance for same-doc-id file collisions (the
        # retired-alias fixture carries two files claiming one D- id): when the
        # op targets live inside ONE of the candidates, that candidate hosts
        # the document; only a genuine no-host/cross-candidate situation stays
        # AMBIGUOUS with sorted path candidates.
        host = _pick_host_document(scan, matches, intent["ops"])
        if host is None:
            return _error_envelope(
                root, corpus, "AMBIGUOUS",
                f"Identifier '{doc_id}' resolves to more than one document under "
                f"root '{root}'; pick one candidate explicitly",
                candidates=[rel for rel, _ in sorted(matches)],
            )
        rel_path, owning_result = host
        doc = owning_result.document
    else:
        rel_path, owning_result = matches[0]
        doc = owning_result.document
    assert doc is not None  # narrowed above

    # Step 4. base_version must equal the current document counter string
    # (D-S3-4/A: absent version counts as "0").
    current_version = doc.version if doc.version not in (None, "") else "0"
    if intent["base_version"] != current_version:
        return _error_envelope(
            root, corpus, "STALE_PRECONDITION",
            f"base_version '{intent['base_version']}' does not match the current "
            f"document version '{current_version}'; the document changed since "
            "the intent was authored",
        )

    # Steps 5–6 (+ MULTI_DOC): resolve every op target inside THIS document.
    elements: list[dict] = []
    preconditions: list[dict] = []
    summary_lines: list[str] = []
    for op in intent["ops"]:
        target = op["target"]
        identifier = target.get("element_id") or target.get("parent_id")
        resolution = _resolve_within(scan.by_id, scan.alias_map, identifier)
        if isinstance(resolution[0], str):
            code, message = resolution[0], resolution[1]
            candidates = resolution[2] if len(resolution) > 2 else None
            return _error_envelope(root, corpus, code, message, candidates)
        element, owner_rel = resolution

        # Decision 5: MULTI_DOC_UNSUPPORTED when the resolved element belongs
        # to another document than the intent's doc_id (both ids named).
        owning_doc_id = _owner_doc_id(scan, owner_rel)
        if owning_doc_id not in (None, doc_id):
            return _error_envelope(
                root, corpus, "MULTI_DOC_UNSUPPORTED",
                f"Operation targets element '{identifier}' owned by document "
                f"'{owning_doc_id}', but the intent declares document "
                f"'{doc_id}': v1 supports exactly one document per intent",
            )

        # Step 6. Recompute the precondition hash from SOURCE and compare;
        # mint/insert_after hash their PARENT subtree (the new element has no
        # identity yet — S3a creates nothing).
        actual = subtree_hash(element)
        if actual != op["precondition_hash"]:
            return _error_envelope(
                root, corpus, "STALE_PRECONDITION",
                f"Precondition hash of '{identifier}' does not match the "
                f"source tree (expected '{op['precondition_hash']}', computed "
                f"'{actual}'): it changed since the intent was authored",
            )

        elements.append(_element_entry(op, element))
        if "element_id" in target:
            preconditions.append(
                {"element_id": element.id, "precondition_hash": actual}
            )
        else:
            preconditions.append(
                {"parent_id": element.id,
                 "paragraph_ordinal": target["paragraph_ordinal"],
                 "precondition_hash": actual}
            )
        summary_lines.append(_summary_line(op, element))

    # Step 7/8. Change report + deterministic intent digest over the RECOMPUTED
    # preimages (same inputs -> same digest; the mint op hashes its parent too).
    recomputed = [{"element_id": p["element_id"], "hash": p["precondition_hash"]}
                  if "element_id" in p else
                  {"parent_id": p["parent_id"], "hash": p["precondition_hash"]}
                  for p in preconditions]
    digest = intent_digest(intent, recomputed)

    # Step 9. Audit: the TARGET document only — parse findings first, then the
    # advisory reference/duplicate-alias findings; other documents never surface.
    extra = _reference_findings_with_dupes_for_doc(
        rel_path, owning_result, corpus, mapping, scan, foreign_or_error
    )
    findings = list(owning_result.findings) + extra
    audit_entries = [_audit_entry(f) for f in findings]
    unaddressed = sorted({f.code for f in findings if f.severity == "advisory"})

    report = {
        "report_id": mint_report_id(),
        "corpus": corpus,
        "doc_id": doc_id,
        "doc_version_before": current_version,
        "doc_version_after": str(int(current_version) + 1),
        "elements": elements,
        "summary_lines": summary_lines[:SUMMARY_LINE_CAP],
        "audit": {"findings": audit_entries, "unaddressed": unaddressed},
        "preconditions": preconditions,
        "intent_digest": digest,
        "status": "prepared",
    }
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "index": {"status": "fresh"},
        "report": report,
        "audit": audit_entries,
    }


# ---------------------------------------------------------------------------
# Resolution helpers
# ---------------------------------------------------------------------------


def _resolve_within(by_id: dict, alias_map: dict, identifier: str):
    """Resolve *identifier* the way ``resolve`` does, within this scan.

    Returns ``(element, rel)`` on success or a failure tuple
    ``(code, message[, candidates])`` when the id is missing, ambiguous or
    alias-cyclic. The walk runs through :func:`~docassist.aliases.walk_alias`
    (retired ids land on their first live successor). Duplicate LIVE claims of
    one id are ID_UNRESOLVED (exact-id discipline); duplicate RETIRED claims
    are AMBIGUOUS with sorted candidates like resolve reports them.
    """
    walk = walk_alias(alias_map, by_id, identifier)

    if walk.kind == "cycle":
        return ("ID_UNRESOLVED",
                f"Identifier '{identifier}' was retired into an alias cycle "
                "under root; no terminal successor exists")

    if walk.kind == "unresolved":
        return ("ID_UNRESOLVED",
                f"No element with identifier '{identifier}' found under root "
                "(exact-id resolution only; retired without successor)")

    if walk.kind == "ambiguous":
        candidates = [_candidate(c) for c in walk.claimants]
        candidates.sort(key=lambda c: (c["path"], c["line"] or 0))
        return ("AMBIGUOUS",
                f"Retired identifier '{walk.chain[-1]}' is claimed by more than "
                "one element under root; no winner is picked, pick one candidate "
                "explicitly", candidates)

    # kinds current | alias: terminal entries by the final live id.
    current = walk.chain[-1]
    entries = by_id.get(current, [])
    if len(entries) > 1:
        return ("ID_UNRESOLVED",
                f"Identifier '{current}' resolves to more than one element "
                "under root; exact-id resolution refuses to pick a winner")
    return (entries[0][0], entries[0][1])


def _pick_host_document(scan, matches: list, ops: list):
    """Host document among colliding same-doc-id files (tolerance rule).

    When several scanned files claim the intent's D- id, a file wins ONLY when
    every op target resolves to exactly one element inside THAT file; otherwise
    None (the caller reports AMBIGUOUS — the targets do not single out one
    candidate).
    """
    candidate_rels = {rel for rel, _ in matches}
    hosted_by: str | None = None
    for op in ops:
        identifier = op["target"].get("element_id") or op["target"].get("parent_id")
        # A retired id may name the target only through its alias chain; the
        # hosting check follows the chain like resolution does (the first live
        # successor's claimant file is the host of the op).
        walk = walk_alias(scan.alias_map, scan.by_id, identifier)
        entries: list[str] = []
        if walk.final is not None:
            element, entry_rel = walk.final
            if entry_rel in candidate_rels:
                entries.append(entry_rel)
        else:
            entries = [entry_rel for element, entry_rel
                       in scan.by_id.get(identifier, [])
                       if entry_rel in candidate_rels]
            if walk.kind == "ambiguous":
                entries = sorted({entry_rel for _, entry_rel in walk.claimants}
                                 & candidate_rels)
        if len(entries) != 1:
            return None
        if hosted_by is None:
            hosted_by = entries[0]
        elif entries[0] != hosted_by:
            return None
    assert hosted_by is not None  # ops is non-empty per schema
    return next((pair for pair in matches if pair[0] == hosted_by), None)


def _owner_doc_id(scan, rel_path: str) -> str | None:
    """The document-level @id of the scanned document at *rel_path*."""
    for rel, result in scan.documents:
        if rel == rel_path and result.document is not None:
            return result.document.id
    return None


__all__ = ["SUMMARY_LINE_CAP", "prepare"]
