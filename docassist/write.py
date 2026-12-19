"""Write path of the documentation assistant — slices S3a/S3b/S3c.

``prepare`` is the READ-ONLY half of the write workflow (target-task.md
§Prepare behavior steps 1–10): it validates an element-intent, resolves every
target by exact id against the SOURCE files, recomputes every per-op
``precondition_hash`` (D-S3-3), checks ``annotation_reviewed`` and returns a
change report plus ``intent_digest`` — writing NOTHING anywhere (no corpus
file, no cache directory, even on failing paths; the cache gate here only
CHECKS freshness through the same read-only helper reads use).

``apply`` is the WRITE half (slice S3b): it re-resolves and re-verifies
EVERYTHING from the source files (never trusting the index), verifies the
provided digest against a fresh recompute, refuses re-application through the
durable changelog record, then serializes the ENTIRE target document into one
temp file in the document's own directory, fsyncs it and commits it with
exactly ONE :func:`os.replace`; the changelog record is appended afterwards
with its own atomic replace (the window between the two renames is the S3c
INCONSISTENT window); an EXISTING index cache is refreshed from the post-write
scan, an absent cache is never created. Every refusal writes NOTHING anywhere.

Slice S3c adds THREE layers on top (write path ONLY):

- integrity gate: after OUT_OF_CORPUS and BEFORE the INDEX_STALE cache gate
  both ``prepare`` and ``apply`` reuse the SHARED read-side helper
  :func:`docassist.read._check_integrity` (imported, never duplicated) — a
  broken post-rename-crash history answers the INCONSISTENT envelope like
  every other gate. The EXCEPTION is the fix arm: when the corpus is exactly
  in the crash state this module can heal (see below), the gate is bypassed
  and apply completes the missing changelog record instead of rewriting the
  document.
- idempotent completion (fix path): a delivered intent whose op targets all
  resolve, whose declared precondition hashes equal the CURRENT subtree
  hashes, whose doc_id names the stamped POST-APPLY document carrying exactly
  ``@changelog: applied <this intent_id>`` and which is version-bumped while
  the changelog lacks the record — apply skips the rewrite/version bump and
  appends ONLY the missing record (ok=true, status "applied",
  ``applied.fix == "changelog-completed"``); base_version is NOT checked on
  that branch (the document already moved on), ALREADY_APPLIED still wins
  whenever the durable record exists.
- UNCOMMITTED_DRIFT advisory (D-S3-6=A): ``_uncommitted_drift_findings``
  probes targeted ``git status --porcelain`` for the target/changelog rel
  paths (NEVER raises, NEVER blocks); findings ride the write-path audit
  buckets as advisory five-key entries. Read operations never invoke git.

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
UNCOMMITTED_DRIFT entries are write-path advisories bound to rel paths
(element_id/line null) — they append AFTER the document-scoped findings and
feed ``unaddressed`` like every other advisory code.

Slice S3b adds :func:`apply`, the actual write step described in the module
docstring above; ``prepare`` itself remains strictly read-only.

See docassist/README.md for the operator call contract (S4a): every ok=true
envelope carries the top-level ``changed_paths`` manifest the CALLER commits
atomically (``[]`` on prepare, ``[doc_rel, changelog_rel]`` plus the cache
rel path only when a pre-existing cache was refreshed on apply); error
envelopes stay unchanged and never carry the key.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile

from .aliases import walk_alias
from .intent import (create_document_precondition_hash, intent_digest,
                     mint_report_id, subtree_hash, validate_intent)
from .mint import mint_id
from .read import (
    _audit_entry,
    _candidate,
    _check_freshness,
    _check_integrity,
    _default_changelog_path,
    _error_envelope,
    _extract_applied_intent_id,
    _invalid_class_map_envelope,
    _parse_s1c_args,
    _reference_findings_with_dupes_for_doc,
    DOC_ID_TAKEN,
    PATH_OCCUPIED,
    scan_corpus,
)

#: Slice S6 (W2): the single-op create gate discriminator — schema-clean
#: intents carrying it take the dedicated create branch everywhere.
_CREATE_KIND = "create_document"


def _is_create(intent: dict) -> bool:
    """True when the (schema-clean) intent is a single-op create intent."""
    return intent["ops"][0].get("op") == _CREATE_KIND


def _create_take(root: str, rel: str, doc_matches: list) -> bool:
    """True when *rel* exists on disk under *root* OR any scanned document
    already lives there (the PATH_OCCUPIED gate of the create branch)."""
    if os.path.exists(os.path.join(root, *rel.split("/"))):
        return True
    return any(r == rel for r, _result in doc_matches)


def _create_check_prepare(root: str, corpus: str, intent: dict) -> dict | None:
    """Prepare-side create gates: DOC_ID_TAKEN then PATH_OCCUPIED. Returns
    the refusal ENVELOPE or None when the id is fresh and the path free."""
    doc_id = intent["doc_id"]
    rel = intent["path"]
    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)
    doc_matches = [(r, res) for r, res in scan.documents
                   if res.document is not None and res.document.id == doc_id]
    if doc_matches:
        return _error_envelope(
            root, corpus, DOC_ID_TAKEN,
            f"Document identifier '{doc_id}' is already owned by a live "
            f"document under root '{root}'; a create_document intent must "
            "name a fresh identifier",
        )
    if _create_take(root, rel, doc_matches):
        return _error_envelope(
            root, corpus, PATH_OCCUPIED,
            f"Cannot create '{rel}': a file already exists at that path under "
            f"root '{root}'; create_document requires the path to be free",
        )
    return None


def _create_check_apply(root: str, corpus: str, intent: dict):
    """Apply-side create gates with the target-task gate order (DOC_ID_TAKEN
    then PATH_OCCUPIED — the heal arm skips both callers). Raises
    :class:`_GateError`; returns nothing when the id is fresh and the path
    free."""
    doc_id = intent["doc_id"]
    rel = intent["path"]
    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        raise _GateError("OUT_OF_CORPUS", scan.out_of_corpus_error)
    doc_matches = [(r, res) for r, res in scan.documents
                   if res.document is not None and res.document.id == doc_id]
    if doc_matches:
        raise _GateError(
            DOC_ID_TAKEN,
            f"Document identifier '{doc_id}' is already owned by a live "
            f"document under root '{root}'; a create_document intent must "
            "name a fresh identifier",
        )
    if _create_take(root, rel, doc_matches):
        raise _GateError(
            PATH_OCCUPIED,
            f"Cannot create '{rel}': a file already exists at that path under "
            f"root '{root}'; create_document requires the path to be free",
        )


def _create_heal_verdict(root: str, cl_path: str, doc_id: str, rel: str,
                         intent: dict) -> tuple[bool, str | None]:
    """The four checkable conditions of the CREATE crash state
    (:func:`_crash_fix_verdict`'s element twin — the per-op resolve loop is
    SKIPPED because the create target is ``{}``):

    1. the parsed document at *root/rel* carries ``@id == doc_id``,
    2. its stamp reads EXACTLY ``applied <intent_id>``,
    3. its version really moved on (not None/""/"0"),
    4. the changelog carries NO record of the intent.

    Returns ``(heal_mode, current_version)``; *current_version* is the moved-
    on version string when condition 3 was evaluated. ALREADY_APPLIED keeps
    winning via condition 4 (record present => never a heal).
    """
    doc = _create_load_doc(root, rel)
    if doc is None or doc.id != doc_id:
        return False, None
    current_version = doc.version if doc.version not in (None, "") else "0"
    if _extract_applied_intent_id(doc.changelog) != intent["intent_id"]:
        return False, current_version
    if current_version in ("0",):
        return False, current_version
    if _changelog_has_intent(cl_path, intent["intent_id"]):
        return False, current_version
    return True, current_version


def _create_load_doc(root: str, rel: str):
    """Parsed document at *root/rel*, or None (missing/unreadable/no id).

    Strictly the parser's verdict (slice S6 adjudication): the canonical
    create layout keeps the metadata line ADJACENT below the H1, so
    :func:`docassist.tree.parse_document` reads ``@id``/``@version``/
    ``@changelog`` normally — the heal-arm forensics need NO reading beyond
    the document contract itself. Strictly in-memory; nothing on disk is
    touched."""
    from .tree import parse_document

    full = os.path.join(root, *rel.split("/"))
    try:
        with open(full, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return None
    parsed = parse_document(text, path=rel.replace(os.sep, "/"))
    return parsed.document


def _create_summary_line(op: dict, title: str, rel: str, rationale: str) -> str:
    """Report summary line of a create op: ``create document '<title>' at
    <path> — <rationale>`` (single op; cap trivially satisfied)."""
    head = f"create document '{title}' at {rel}"
    return f"{head} — {rationale}".rstrip(" ")


def _create_doc_text(intent: dict) -> str:
    """Exact canonical bytes-shape text of the brand-new document:
    ``# title``, metadata line (canonical field order) ADJACENT below the H1,
    blank, body paragraphs blank-separated, exactly ONE trailing newline at
    EOF. The metadata line MUST be the line directly under the heading: the
    strict parser (tree.read_metadata) reads it nowhere else, so a blank-line
    separation would leave the created document's @id unparsed — permanently
    unaddressable — and blind the integrity gate / fix arm to its own stamp."""
    op = intent["ops"][0]
    meta_fields = {"id": intent["doc_id"],
                   "version": "1",
                   "changelog": f"applied {intent['intent_id']}"}
    ordered = {n: meta_fields[n] for n in _DOC_FIELD_ORDER if n in meta_fields}
    lines = [f"# {intent['title']}", _build_metadata_line(ordered), ""]
    for para in _split_paragraphs(op.get("body", "")):
        if lines and lines[-1] != "":
            lines.append("")
        lines.extend(para)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"

#: Cap of human-readable lines in a change report (contract: <= 7).
SUMMARY_LINE_CAP = 7


# ---------------------------------------------------------------------------
# Slice S3c: UNCOMMITTED_DRIFT probe (write path only — reads NEVER git-probe)
# ---------------------------------------------------------------------------


def _uncommitted_drift_findings(root: str, rel_paths) -> list[dict]:
    """Advisory ``UNCOMMITTED_DRIFT`` entries for dirty *rel_paths* under *root*.

    Contract (target-task.md §Detection details): one targeted
    ``git status --porcelain -- <rel>`` per rel path with
    cwd ``os.path.realpath(root)``; ANY porcelain output yields exactly ONE
    five-key entry ``{code, severity, message, element_id, line}`` with
    code ``UNCOMMITTED_DRIFT``, severity ``advisory``, a message naming the
    rel path and nulls where unknown. NEVER raises: missing git executable,
    root outside any repo, a corrupt ``.git``, an absent path or non-string
    inputs all answer silence (``[]``); a missing root is silent too (the
    OUT_OF_CORPUS gate owns that refusal upstream). Strictly write-path: no
    read operation ever invokes git.
    """
    findings: list[dict] = []
    if not isinstance(rel_paths, (list, tuple)):
        return findings
    paths = [str(p) for p in rel_paths if isinstance(p, str) and p]
    if not paths:
        return findings
    try:
        full_root = os.path.realpath(str(root))
        if not os.path.isdir(full_root):
            return findings
        # One targeted porcelain call for the WHOLE pathspec list (a single
        # git invocation per probe, like the contract's targeted status run);
        # non-empty output means at least one listed path is dirty.
        proc = subprocess.run(
            ["git", "status", "--porcelain", "--", *paths],
            cwd=full_root, capture_output=True, text=True, timeout=30,
        )
    except Exception:
        return findings  # contract: never raises (no git / bad root / anything)
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return findings
    message = ("Uncommitted changes detected under git for corpus path(s): "
               + ", ".join(paths))
    findings.append({
        "code": "UNCOMMITTED_DRIFT",
        "severity": "advisory",
        "message": message,
        "element_id": None,
        "line": None,
    })
    return findings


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

    Steps in order: schema validation → OUT_OF_CORPUS → S3c integrity gate
    (shared read-side helper; the fix arm may pass a healed intent through as
    an ordinary report — base_version is NOT checked on that branch, the
    document already moved on; the arm activates for every caller that passes
    no changelog (``changelog is None``) — in-process calls AND the default
    CLI flow; an explicit changelog path, e.g. the CLI ``--changelog`` flag,
    keeps prepare on the plain integrity refusal there) → INDEX_STALE cache
    gate → doc resolution
    (PARSE_ERROR of the target file first) → base_version check → per-op
    target resolution + precondition re-check + review check → report assembly
    with the target-document-only audit plus UNCOMMITTED_DRIFT advisories.
    NEVER writes.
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
    # the S3c integrity gate (after OUT_OF_CORPUS, BEFORE INDEX_STALE — a
    # broken history outranks a stale cache), then the cache gate exactly like
    # the read operations. ``heal_mode`` marks an intent that is itself the
    # documented fix arm of the crash state (see _prepare_fix_arm_env).
    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)

    cl_path = _default_changelog_path(root, corpus) if changelog is None else changelog

    def _drift_rel_paths(target_rel):
        """Rel paths of the S3c drift probe: target document (when resolved)
        plus the per-corpus changelog."""
        rels = []
        if target_rel is not None:
            rels.append(target_rel)
        try:
            rels.append(os.path.relpath(cl_path, root).replace(os.sep, "/"))
        except ValueError:  # pragma: no cover — different drives (Windows)
            pass
        return rels

    # The S1c class map / foreign roots feed the advisory findings ONLY (step
    # 9); a malformed map entry is an envelope error like in every read op.
    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        return _invalid_class_map_envelope(root, corpus, foreign_or_error["message"])

    # Integrity gate (S3c): the SHARED read-side helper — imported from
    # :mod:`docassist.read`, never duplicated. When the history is broken and
    # THIS very intent meets every fix-arm condition (post-apply stamp naming
    # it + missing record + fresh op hashes), prepare answers the ordinary
    # ok=true report instead of INCONSISTENT; anything else refuses normally.
    # The fix arm activates whenever ``changelog is None``: the default CLI
    # flow included (cli.py passes ``--changelog`` through verbatim, so an
    # absent flag arrives as None), while an explicit ``--changelog PATH``
    # keeps the strict refusal; apply's own fix branch is unchanged.
    integrity = _check_integrity(root, corpus, scan, changelog=cl_path)
    heal_mode = False
    if integrity is not None:
        # Slice S6 (W2): the CREATE heal arm is the twin of the element fix
        # arm below — same no-changelog precedent (``changelog is None``; the
        # default CLI flow included), asked ONLY when the shared integrity
        # gate armed. The canonical create layout stamps ADJACENT under the H1,
        # so the scan sees the stamp exactly like every element crash: no
        # second, gate-blind ask is needed (or wanted).
        if changelog is None:
            healed_env = (_prepare_create_fix_arm_env(root, corpus, intent, cl_path)
                          if _is_create(intent)
                          else _prepare_fix_arm_env(
                              root, corpus, intent, scan, cl_path, mapping,
                              foreign_or_error))
            if healed_env is not None:
                return healed_env
        return integrity

    stale = _check_freshness(root, corpus)
    if stale is not None:
        return stale

    # Slice S6 (W2): the create branch — a single-op create_document intent
    # never resolves a target document (it has none yet); it runs its own
    # gate order DOC_ID_TAKEN → PATH_OCCUPIED → base_version → hash and
    # answers the identical envelope shape with create-shaped report values.
    if _is_create(intent):
        refusal = _create_check_prepare(root, corpus, intent)
        if refusal is not None:
            return refusal
        rel = intent["path"]
        declared = intent["ops"][0]["precondition_hash"]
        actual = create_document_precondition_hash(rel)
        if intent["base_version"] != "0":
            return _error_envelope(
                root, corpus, "STALE_PRECONDITION",
                f"base_version '{intent['base_version']}' does not match the "
                "current document version '0'; a new document has no version "
                "history (base_version must be '0')",
            )
        if declared != actual:
            return _error_envelope(
                root, corpus, "STALE_PRECONDITION",
                f"Precondition hash of '{rel}' does not match the source tree "
                f"(expected '{declared}', computed '{actual}'): the path is "
                "not free exactly as the intent declares",
            )
        op = intent["ops"][0]
        entry = {
            "change_kind": "create_document",
            "id": intent["doc_id"],
            "kind": "DOC",
            "label": intent["title"],
            "one_line": op.get("rationale")
                        or f"creates document '{intent['title']}'",
        }
        preconditions = [{"path": rel, "precondition_hash": declared}]
        digest = intent_digest(intent, [{"path": rel, "hash": declared}])
        drift_entries = _uncommitted_drift_findings(root, [
            os.path.relpath(cl_path, root).replace(os.sep, "/")])
        audit_entries = list(drift_entries)
        unaddressed = sorted({e["code"] for e in drift_entries})
        report = {
            "report_id": mint_report_id(),
            "corpus": corpus,
            "doc_id": intent["doc_id"],
            "doc_version_before": "0",
            "doc_version_after": "1",
            "elements": [entry],
            "summary_lines": [_create_summary_line(
                op, intent["title"], rel, op.get("rationale") or "")][:SUMMARY_LINE_CAP],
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
            # Prepare writes NOTHING anywhere (identical to the element path).
            "changed_paths": [],
        }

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
    # (D-S3-4/A: absent version counts as "0"). The fix arm EXEMPTS this check
    # only when ``_prepare_fix_arm_env`` already PROVED this exact intent can
    # heal the crash state; every other tree keeps the unconditional refusal
    # (the tests pin prepare refusing bv="99" on an unversioned document).
    current_version = doc.version if doc.version not in (None, "") else "0"
    if not heal_mode and intent["base_version"] != current_version:
        return _error_envelope(
            root, corpus, "STALE_PRECONDITION",
            f"base_version '{intent['base_version']}' does not match the current "
            f"document version '{current_version}'; the document changed since "
            "the intent was authored",
        )

    # Steps 5–6 (+ MULTI_DOC): resolve every op target inside THIS document.
    elements: list[dict] = []
    preconditions: list[dict] = []
    op_targets: list[tuple[str, object]] = []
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
        op_targets.append((identifier, element))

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
    # S3c UNCOMMITTED_DRIFT advisories (D-S3-6=A): write path ONLY, never
    # blocking — appended after the document-scoped findings.
    drift_entries = _uncommitted_drift_findings(root, _drift_rel_paths(rel_path))
    audit_entries = [_audit_entry(f) for f in findings] + drift_entries
    unaddressed = sorted({f.code for f in findings if f.severity == "advisory"}
                         | {e["code"] for e in drift_entries})

    report = {
        "report_id": mint_report_id(),
        "corpus": corpus,
        "doc_id": doc_id,
        "doc_version_before": current_version,
        "doc_version_after": str(int(current_version) + 1),
        "elements": elements,
        "summary_lines": _prepare_summary_lines(intent, op_targets, heal_mode),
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
        # Slice S4a transport contract: prepare writes NOTHING anywhere, so
        # the caller's commit manifest is always the empty list here. Error
        # envelopes never carry this key (contract symmetry).
        "changed_paths": [],
    }


# ---------------------------------------------------------------------------
# Slice S3c: fix-arm helpers (prepare pass-through + apply completion branch)
# ---------------------------------------------------------------------------


def _changelog_has_intent(cl_path: str, intent_id: str) -> bool:
    """True when ANY markdown record line of the changelog already names
    *intent_id*.

    Reuses the read-side whole-file parser (:func:`docassist.read._changelog_records`):
    every ``- intent ...`` record line under the H1, source order. Any file/parse
    state without such a line counts as "no record" — exactly what the integrity
    gate flags, so this is its inverse predicate for one intent. Position-
    independent since DA-2: a record naming the intent ANYWHERE rules out a fix.
    """
    from .read import _changelog_records, _changelog_records_are_consistent

    _exists, _records, records = _changelog_records(cl_path)
    return _changelog_records_are_consistent(records, intent_id)


def _fix_arm_record_digest(root: str, corpus: str, intent: dict, digest: str) -> str | None:
    """The 64-hex digest the healed record must carry; None when nothing heals.

    The gate-7 formulation mirrored in-process: intent as delivered + the op's
    DECLARED precondition hashes keyed by resolved identity (identical to what
    ``_apply_checked`` recomputes at gate 7 — so the returned value IS the
    verified digest whenever the caller checked it). A refusal-shaped return
    (not even a guess) keeps every non-healing tree on the normal gates.
    """
    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return None
    doc_id = intent["doc_id"]
    matches = [(rel, result) for rel, result in scan.documents
               if result.document is not None and result.document.id == doc_id]
    if len(matches) != 1:
        return None  # zero or ambiguous document match: never heal silently
    preimages: list[dict] = []
    for op in intent["ops"]:
        target = op["target"]
        identifier = target.get("element_id") or target.get("parent_id")
        try:
            element, _owner_rel = _resolve_target_in_scan(scan, identifier)
        except _GateError:
            return None  # unresolvable/ambiguous op token: no heal candidate
        entry: dict = {"hash": op["precondition_hash"]}
        if "element_id" in target:
            entry["element_id"] = element.id
        else:
            entry["parent_id"] = element.id
            entry["paragraph_ordinal"] = target["paragraph_ordinal"]
        preimages.append(entry)
    fresh = intent_digest(intent, preimages)
    return fresh if fresh == digest else None


def _crash_fix_verdict(doc, intent: dict, scan, cl_path: str):
    """Fix-arm discriminator verdict ``(heal_mode, current_version)``.

    Heal mode iff ALL of (orchestrator canon B2/B3):

    1. the intent targets document *doc* (by doc_id),
    2. *doc* is stamped EXACTLY with this intent's id
       (``@changelog == "applied <intent_id>"``, read.py stamp logic),
    3. the changelog carries NO record of this intent (no record anywhere — at
       any position — names the needle; DA-2: not head-only),
    4. *doc*'s version really moved on (not None/""/"0"),
    5. every op target resolves to ONE element owned by the intent's document
       (freshness of the declared precondition hashes is NOT checked here: an
       UNRESOLVABLE token must outrank the plain integrity refusal, so the
       callers refuse it with their own resolve-family code instead — see
       ``_prepare_fix_arm_env`` / apply's ``_fix_arm_verdict``; a hash mismatch
       then falls out as STALE_PRECONDITION downstream).

    ALREADY_APPLIED precedence: condition 3 false => never a fix (the plain
    second apply stays ALREADY_APPLIED). When healing, base_version is NOT
    consulted anywhere — the document already moved on.
    """
    current_version = doc.version if doc.version not in (None, "") else "0"
    intent_id = intent["intent_id"]
    if doc.id != intent["doc_id"]:
        return False, current_version
    if _extract_applied_intent_id(doc.changelog) != intent_id:
        return False, current_version
    if current_version in ("0",):
        return False, current_version
    if _changelog_has_intent(cl_path, intent_id):
        return False, current_version
    # Slice S6 (W2): a create op has target {} — there is nothing to resolve;
    # the heal conditions 1-4 carry the whole verdict (apply's create branch
    # re-proves the stamp against its own path before healing).
    if intent["ops"][0].get("op") == "create_document":
        return True, current_version
    for op in intent["ops"]:
        target = op["target"]
        identifier = target.get("element_id") or target.get("parent_id")
        resolution = _resolve_within(scan.by_id, scan.alias_map, identifier)
        if isinstance(resolution[0], str):
            # Unresolvable/ambiguous token: still a heal CANDIDATE (conditions
            # 1-4 hold); the caller refuses with the resolve-family envelope.
            return True, current_version
        owning_doc_id = _owner_doc_id(scan, resolution[1])
        if owning_doc_id not in (None, intent["doc_id"]):
            return False, current_version
    return True, current_version


def _prepare_fix_arm_env(root: str, corpus: str, intent: dict, scan,
                         cl_path: str, mapping, foreign_or_error):
    """Ordinary prepare ok=true report over a healable crash state, or a
    refusal envelope; None when this is simply not a heal candidate.

    Conditions are the full :func:`_crash_fix_verdict` five (never-applied
    stamped trees fail condition 4 and stay INCONSISTENT refusals). base_version
    is NEVER compared on this branch; the report shape is unchanged except that
    ``summary_lines`` describe the recorded (already-landed) work instead of a
    hypothetical next bump. Once the arm IS active, its op targets are still
    resolved: an UNRESOLVABLE token refuses with ID_UNRESOLVED naming it (the
    verdict's fresh-hash proof could never have passed anyway), never the plain
    integrity refusal — mirrors apply's ``_fix_arm_verdict`` discipline.
    """
    doc_id = intent["doc_id"]
    matches = [(rel, result) for rel, result in scan.documents
               if result.document is not None and result.document.id == doc_id]
    if len(matches) != 1:
        return None
    rel_path, owning_result = matches[0]
    doc = owning_result.document
    assert doc is not None
    heal_mode, current_version = _crash_fix_verdict(doc, intent, scan, cl_path)
    if not heal_mode:
        return None

    elements: list[dict] = []
    preconditions: list[dict] = []
    op_targets: list[tuple[str, object]] = []
    for op in intent["ops"]:
        target = op["target"]
        identifier = target.get("element_id") or target.get("parent_id")
        resolution = _resolve_within(scan.by_id, scan.alias_map, identifier)
        if isinstance(resolution[0], str):
            code, message = resolution[0], resolution[1]
            candidates = resolution[2] if len(resolution) > 2 else None
            return _error_envelope(root, corpus, code, message, candidates)
        element, owner_rel = resolution
        elements.append(_element_entry(op, element))
        if "element_id" in target:
            preconditions.append(
                {"element_id": element.id, "precondition_hash": op["precondition_hash"]})
        else:
            preconditions.append(
                {"parent_id": element.id,
                 "paragraph_ordinal": target["paragraph_ordinal"],
                 "precondition_hash": op["precondition_hash"]})
        op_targets.append((identifier, element))

    recomputed = [{"element_id": p["element_id"], "hash": p["precondition_hash"]}
                  if "element_id" in p else
                  {"parent_id": p["parent_id"], "hash": p["precondition_hash"]}
                  for p in preconditions]
    digest = intent_digest(intent, recomputed)

    extra = _reference_findings_with_dupes_for_doc(
        rel_path, owning_result, corpus, mapping, scan, foreign_or_error
    )
    findings = list(owning_result.findings) + extra
    drift_entries = _uncommitted_drift_findings(root, [
        rel_path] + ([os.path.relpath(cl_path, root).replace(os.sep, "/")]
                     if os.path.relpath(cl_path, root) and not \
                        os.path.relpath(cl_path, root).startswith("..") else []))
    audit_entries = [_audit_entry(f) for f in findings] + drift_entries
    unaddressed = sorted({f.code for f in findings if f.severity == "advisory"}
                         | {e["code"] for e in drift_entries})

    report = {
        "report_id": mint_report_id(),
        "corpus": corpus,
        "doc_id": doc_id,
        "doc_version_before": current_version,
        "doc_version_after": current_version,
        "elements": elements,
        "summary_lines": _prepare_summary_lines(intent, op_targets, True),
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


def _prepare_create_fix_arm_env(root: str, corpus: str, intent: dict,
                                cl_path: str):
    """Ordinary prepare ok=true report over a CREATE healable crash state, or
    None when this is simply not a create-crash candidate.

    The create twin of :func:`_prepare_fix_arm_env` (element precedent kept:
    callers that pass no changelog only). Conditions are the four of
    :func:`_create_heal_verdict` (the per-op resolve loop never runs — the
    create target is ``{}``). DOC_ID_TAKEN/PATH_OCCUPIED are SKIPPED here:
    the document legitimately exists on this branch. base_version stays
    UNCHECKED (the document already moved on); versions are pinned at the
    CURRENT one ("1" for every normal crash) because no second bump ever
    happens; the digest recomputes from the DECLARED create preimage exactly
    like apply's gate-7 formulation.
    """
    rel = intent["path"]
    heal_mode, current_version = _create_heal_verdict(
        root, cl_path, intent["doc_id"], rel, intent)
    if not heal_mode:
        return None
    declared = intent["ops"][0]["precondition_hash"]
    version = current_version or "1"
    op = intent["ops"][0]
    entry = {
        "change_kind": "create_document",
        "id": intent["doc_id"],
        "kind": "DOC",
        "label": intent["title"],
        "one_line": op.get("rationale")
                    or f"creates document '{intent['title']}'",
    }
    preconditions = [{"path": rel, "precondition_hash": declared}]
    digest = intent_digest(intent, [{"path": rel, "hash": declared}])
    drift_entries = _uncommitted_drift_findings(root, [
        os.path.relpath(cl_path, root).replace(os.sep, "/")])
    audit_entries = list(drift_entries)
    unaddressed = sorted({e["code"] for e in drift_entries})
    report = {
        "report_id": mint_report_id(),
        "corpus": corpus,
        "doc_id": intent["doc_id"],
        "doc_version_before": version,
        "doc_version_after": version,
        "elements": [entry],
        "summary_lines": [_create_summary_line(
            op, intent["title"], rel, op.get("rationale") or "")][:SUMMARY_LINE_CAP],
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


def _prepare_summary_lines(intent: dict, op_targets: list, heal_mode: bool) -> list[str]:
    """Summary lines of a prepared report (cap SUMMARY_LINE_CAP).

    Heal mode restates the ops in the PAST tense — the change they describe
    already landed on the stamped document; only the record was lost.
    """
    builder = _summary_line_applied if heal_mode else _summary_line
    return [builder(op, element) for (_identifier, element), op
            in zip(op_targets, intent["ops"])][:SUMMARY_LINE_CAP]


# ---------------------------------------------------------------------------
# apply (slice S3b) — the single-document atomic write
# ---------------------------------------------------------------------------

#: Canonical metadata-field order of a document line (D-S3-4/A). ``replaces``
#: is an element-only field in the strict parser but stays last per contract.
_DOC_FIELD_ORDER = ("id", "annotation", "version", "status", "changelog", "replaces")


def _parse_metadata_fields(line: str) -> dict | None:
    """Ordered ``{name: value}`` map of one well-formed metadata line, or None.

    Uses the strict :func:`~docassist.metadata.parse_metadata_line` rules so
    only parsable lines are ever rewritten; field ORDER follows canonical
    :data:`_DOC_FIELD_ORDER` and unknown fields keep their original relative
    order at the end.
    """
    from .metadata import COMMENT_OPEN, parse_metadata_line

    text = line.strip()
    if not text.startswith(COMMENT_OPEN):
        return None
    close_at = text.find("-->", len(COMMENT_OPEN))
    if close_at < 0:
        return None
    if text[close_at + 3:].strip():
        return None
    inner = text[len(COMMENT_OPEN):close_at]
    values: dict[str, str] = {}
    for part in inner.split("|"):
        m = re.match(r"^@([A-Za-z]+)\s*:\s*(.*)$", part.strip())
        if m is None:
            return None
        values[m.group(1)] = m.group(2).strip()
    known = [n for n in _DOC_FIELD_ORDER if n in values]
    rest = [n for n in values if n not in _DOC_FIELD_ORDER]
    ordered = {n: values[n] for n in known + rest}
    # The shared parser rejects empty annotations, duplicates and bad ids on
    # its own; reuse it as the authority for what counts as well-formed.
    _, error = parse_metadata_line(line, is_document=True)
    if error is not None:
        # An element line (no version/status/changelog allowed there is fine to
        # rewrite); retry the element form before giving up.
        _, error = parse_metadata_line(line, is_document=False)
        if error is not None:
            return None
    return ordered


def _build_metadata_line(fields: dict) -> str:
    """Render *fields* (ordered) as one metadata comment line."""
    parts = [f"@{name}: {value}" for name, value in fields.items()]
    return "<!-- " + " | ".join(parts) + " -->"


_HEADING_LINE_RE = re.compile(r"^(#{1,6})(\s|$)")


def _element_spans(lines: list[str], doc_start: int) -> dict[tuple[int, str], tuple[int, int]]:
    """Span of every parsed structural element over 0-based line indices.

    Keyed ``(line, label)`` because labels can repeat. An element's span runs
    from its heading line to the line BEFORE the next heading of same-or-
    shallower depth (end of file otherwise), exactly like the two-level tree
    model; the document spans from its H1 likewise. Heading levels deeper than
    the two-level model still bound spans (a skipped deep heading ends the
    previous element's body even though the parser attaches its content).
    """
    heads: list[tuple[int, int]] = []  # (idx, level) of every ATX heading line
    for idx in range(doc_start, len(lines)):
        m = _HEADING_LINE_RE.match(lines[idx])
        if m is not None:
            heads.append((idx, len(m.group(1))))
    spans: dict[tuple[int, str], tuple[int, int]] = {}
    for pos, (h_idx, level) in enumerate(heads):
        end = len(lines)
        for n_idx, n_level in heads[pos + 1:]:
            if n_level <= level:
                end = n_idx
                break
        m = _HEADING_LINE_RE.match(lines[h_idx])
        label = lines[h_idx][len(m.group(1)):].lstrip("#").rstrip("#").strip()
        spans[(h_idx, label)] = (h_idx, end)
    return spans


def _find_doc_metadata_index(lines: list[str], doc_start: int) -> int | None:
    """Index of the document's metadata line directly below its H1, else None."""
    from .metadata import is_metadata_candidate

    nxt = doc_start + 1
    if nxt >= len(lines) or not is_metadata_candidate(lines[nxt]):
        return None
    return nxt


def _paragraph_ranges(lines: list[str], start: int, end: int) -> list[tuple[int, int]]:
    """Blank-line-separated paragraph ranges inside ``lines[start:end]``.

    Metadata lines directly below headings inside the range never open or join
    a paragraph; ranges are half-open ``[begin, finish)`` skipping blank
    separator lines between paragraphs.
    """
    from .metadata import is_metadata_candidate

    ranges: list[tuple[int, int]] = []
    begin: int | None = None
    i = start
    while i < end:
        line = lines[i]
        is_meta = False
        if is_metadata_candidate(line):
            # A metadata-looking line is only excluded when it sits directly
            # below a heading (otherwise it is ordinary body text per D2-A).
            if i > start and _HEADING_LINE_RE.match(lines[i - 1]) is not None:
                is_meta = True
        if is_meta or not line.strip():
            if begin is not None:
                ranges.append((begin, i))
                begin = None
        elif begin is None:
            begin = i
        i += 1
    if begin is not None:
        ranges.append((begin, end))
    return ranges


def _atomic_write_bytes(path: str, payload: bytes) -> None:
    """One atomic commit: temp file in *path*'s directory, fsync, os.replace.

    The temp file is removed on any failure path (crash-contract hygiene);
    no leftover temp names survive a refusal or an exception.
    """
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".docassist-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def _append_changelog(path: str, corpus: str, record: str) -> None:
    """Append one record to the changelog document, atomically.

    The canonical H1 header is ``# <corpus> changelog`` (D-S3-1/A — the LABEL,
    never the file name); the first record creates the file with that header,
    one blank line and the record; later applies append while preserving prior
    bytes EXACTLY. A pre-existing file WITHOUT any H1 keeps its original text
    untouched and gains the header + record after it (files without an H1-id
    are legal and skipped by scan). The whole document is rewritten through
    one temp file plus os.replace in the same directory (never in-place).
    """
    existing = ""
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            existing = fh.read()
    from .tree import parse_document

    has_h1 = bool(existing.strip()) and \
        parse_document(existing, path="<changelog>").document is not None
    header = f"# {corpus} changelog\n"
    if not has_h1:
        new_text = header + "\n" + (existing or "") + record + "\n"
    else:
        if not existing.endswith("\n"):
            existing += "\n"
        new_text = existing + record + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    _atomic_write_bytes(path, new_text.encode("utf-8"))


def _changelog_record(intent_id: str, digest: str, doc_id: str, v_before: str,
                      v_after: str, elements_field: str, summary: str) -> str:
    """One markdown changelog record line (D-S3-1/A template literal)."""
    return (f"- intent {intent_id} digest {digest} doc {doc_id} "
            f"v{v_before}->v{v_after} elements {elements_field}: {summary}")


def _one_line_summary(op: dict, resolved_id: str) -> str:
    """The record's trailing ``<one_line-summary>``: rationale, sanitized."""
    text = (op.get("rationale") or "").replace("\n", " ").strip()
    if not text:
        text = f"{op['op']} on '{resolved_id}'"
    return text


class _DocRewriter:
    """In-memory line-buffer editor for the target document.

    Holds the original file text and produces the serialized replacement text.
    Every buffered edit carries the ORIGINAL 0-based line index it refers to;
    ``serialize`` consumes them in DESCENDING original-index order (the
    contract's delete-safe processing) over one shared cursor, so earlier
    edits never disturb later positions. Ops that touch overlapping original
    line ranges are refused by the caller before any edit is planned; each op's
    touch interval lives in ``_EditPlan.spans_by_op`` (NOT its whole subtree
    span — BLG-sess-docassist-pilot-2).
    """

    def __init__(self, original_text: str, rel_path: str) -> None:
        self.original_text = original_text
        self.rel_path = rel_path
        self.lines = original_text.splitlines()
        self.ends_with_newline = original_text.endswith("\n")
        result = _parse_for_lines(self.lines)
        self.doc_start = result["doc_start"]
        self.spans = result["spans"]
        # Each entry: (orig_start, orig_end_exclusive, kind, payload).
        #   "replace": payload list[str], replaces lines [start, end);
        #   "delete":  no payload, drops lines [start, end);
        #   "insert":  payload list[str], inserted AFTER line start-1, i.e.
        #              an EMPTY range positioned at that boundary.
        self.actions: list[tuple[int, int, str, object]] = []

    # -- span helpers -------------------------------------------------------

    def heading_line_of(self, element_line: int | None) -> int:
        """0-based line index of an element's heading from its parsed line."""
        assert element_line is not None  # every resolved tree element has one
        return element_line - 1

    def locate_by_line(self, heading_idx: int) -> tuple[int, int]:
        """The span whose heading sits at *heading_idx* (0-based)."""
        for (_h_idx, _label), span in self.spans.items():
            if span[0] == heading_idx:
                return span
        raise AssertionError(
            f"no element heading on line {heading_idx + 1} of {self.rel_path}"
        )  # pragma: no cover

    def replace_range(self, start: int, end: int, block: list[str]) -> None:
        """Replace original lines ``[start, end)`` with *block*."""
        self.actions.append((start, end, "replace", list(block)))

    def remove_range(self, start: int, end: int) -> None:
        """Delete original lines ``[start, end)`` entirely."""
        self.actions.append((start, end, "delete", None))

    def insert_after_line(self, idx: int, block: list[str],
                          *, consume_blank: bool = False) -> None:
        """Insert *block* after original line *idx* (idx may be -1 for top).

        With *consume_blank* the single blank separator line immediately after
        *idx* is absorbed into the insertion window instead of surviving next
        to the block (insert-after anchor semantics pinned by S3b tests).
        """
        end = idx + 1
        if consume_blank and end < len(self.lines) and not self.lines[end].strip():
            end += 1
        self.actions.append((idx + 1, end, "insert", list(block)))

    def serialize(self) -> str:
        """Consume every buffered action and render the new file text."""
        out: list[str] = []
        pos = 0  # first not-yet-emitted original line index
        for start, end, _kind, payload in sorted(
                self.actions, key=lambda a: (a[0], a[1])):
            if start > pos:
                out.extend(self.lines[pos:start])
            if payload:
                out.extend(payload)
            pos = max(pos, end)
        out.extend(self.lines[pos:])
        return "\n".join(out) + ("\n" if self.ends_with_newline else "")


def _parse_for_lines(lines: list[str]) -> dict:
    """Heading spans over a raw line list (shared by locator/rewriter)."""
    doc_start: int | None = None
    for idx, raw in enumerate(lines):
        m = _HEADING_LINE_RE.match(raw)
        if m is not None and len(m.group(1)) == 1:
            doc_start = idx
            break
    assert doc_start is not None  # caller guarantees a parsed document
    return {"doc_start": doc_start, "spans": _element_spans(lines, doc_start)}


def _resolve_target_in_scan(scan, identifier: str):
    """Resolve within one scan; returns ``(element, owner_rel)`` or raises.

    Element-level failures keep the exact prepare wording so both halves of
    the workflow answer identically for an unresolvable id (ID_UNRESOLVED
    naming the token). Document-level resolution lives in ``_apply_checked``.
    """
    walk = walk_alias(scan.alias_map, scan.by_id, identifier)
    if walk.kind == "cycle":
        raise _GateError(
            "ID_UNRESOLVED",
            f"Identifier '{identifier}' was retired into an alias cycle under "
            "root; no terminal successor exists",
        )
    if walk.kind == "unresolved":
        raise _GateError(
            "ID_UNRESOLVED",
            f"No element with identifier '{identifier}' found under root "
            "(exact-id resolution only; retired without successor)",
        )
    if walk.kind == "ambiguous":
        candidates = [_candidate(c) for c in walk.claimants]
        candidates.sort(key=lambda c: (c["path"], c["line"] or 0))
        raise _GateError(
            "AMBIGUOUS",
            f"Retired identifier '{walk.chain[-1]}' is claimed by more than one "
            "element under root; no winner is picked, pick one candidate "
            "explicitly",
            candidates,
        )
    current = walk.chain[-1]
    entries = scan.by_id.get(current, [])
    if len(entries) > 1:
        raise _GateError(
            "ID_UNRESOLVED",
            f"Identifier '{current}' resolves to more than one element under "
            "root; exact-id resolution refuses to pick a winner",
        )
    return entries[0]


class _GateError(Exception):
    """Internal envelope-error carrier; unwrapped by ``apply``'s try-block."""

    def __init__(self, code: str, message: str, candidates=None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.candidates = candidates


def _overlapping(i_span, j_span) -> bool:
    return i_span[0] < j_span[1] and j_span[0] < i_span[1]


def apply(root: str, corpus: str, intent: dict, digest: str, *, class_map=(),
          corpus_roots=(), changelog=None, _mint_override=None) -> dict:
    """Atomically apply one verified element-intent to its target document.

    Re-resolves and re-verifies EVERYTHING from the source files (the index is
    used only as a staleness GATE and refreshed afterwards); verifies *digest*
    against a fresh recompute (:data:`docassist.intent.intent_digest`), refuses
    re-application through the durable changelog record (ALREADY_APPLIED wins
    over a now-stale base_version), checks op preconditions, detects ops whose
    ACTUAL touched lines intersect (touch intervals — not subtree spans, so
    parent+descendant edits coexist; INCONSISTENT naming both op indices), then
    performs TWO writes and nothing more: ONE atomic replace of the ENTIRE
    target document (version bumped per D-S3-4/A, metadata rebuilt in
    canonical field order; a
    replace_annotation op targeting the DOCUMENT element folds its annotation
    into that same rebuild, so the document keeps ONE metadata line carrying
    annotation + bumped version + changelog stamp and the record's
    v{n}->v{n+1} transition is truthful — BLG-sess-docassist-pilot-3) followed
    by an atomic append of ONE changelog record (created when absent,
    D-S3-1/A).
    An EXISTING index cache is rebuilt from the post-write scan (D-S3-7/A);
    an absent cache is NEVER created. Any gate failure writes NOTHING anywhere
    and leaves no temp files behind.

    *changelog* names the exempt per-corpus document (default
    ``<root>/CHANGELOGS/<corpus>.md``). *_mint_override* is the documented
    TEST SEAM: a callable taking the full taken-id set (every live and alias id
    of the scan) returning the id to mint, bypassing :func:`docassist.mint.mint_id`.
    """
    try:
        return _apply_checked(root, corpus, intent, digest, class_map,
                              corpus_roots, changelog, _mint_override)
    except _GateError as exc:
        candidates = exc.candidates if exc.candidates is not None else None
        return _error_envelope(root, corpus, exc.code, exc.message, candidates)


def _apply_checked(root: str, corpus: str, intent: dict, digest: str,
                   class_map, corpus_roots, changelog, _mint_override) -> dict:
    # Gate 1+2: schema, then annotation review (BEFORE anything touches disk).
    violations = validate_intent(intent)
    if violations:
        path, reason = violations[0]
        raise _GateError(
            "MALFORMED_INTENT",
            f"Intent violates the element-intent schema at '{path}': {reason}",
        )
    for index, op in enumerate(intent["ops"]):
        if op.get("op") in ("replace_annotation", "rename_label", "mint") \
                and op.get("annotation_reviewed") is False:
            raise _GateError(
                "ANNOTATION_UNREVIEWED",
                f"Op ops[{index}] of kind '{op['op']}' touches annotation/label "
                "but annotation_reviewed is false; confirm the annotation "
                "review before applying",
            )

    # Gate 3+4: corpus scope, then the SHARED S3c integrity gate (after
    # OUT_OF_CORPUS, BEFORE INDEX_STALE — same helper the reads use, imported
    # not duplicated), then the cache gate. The fix arm bypasses BOTH gates on
    # a healable crash state: ALREADY_APPLIED (record present) never fires
    # there by construction, and a fresh post-apply tree cannot carry a stale
    # cache when this intent's own hashes match its bytes.
    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        raise _GateError("OUT_OF_CORPUS", scan.out_of_corpus_error)
    cl_path = _default_changelog_path(root, corpus) if changelog is None else changelog

    # Slice S6 (W2): a single-op create_document intent leaves this function
    # for its dedicated branch — every existing element gate above and below
    # stays byte-for-byte unchanged for the six element kinds.
    if _is_create(intent):
        return _apply_create_checked(root, corpus, intent, digest, class_map,
                                     corpus_roots, cl_path)

    def _drift_rel_paths(target_rel):
        """Rel paths of the S3c drift probe: target document (when resolved)
        plus the per-corpus changelog."""
        rels = []
        if target_rel is not None:
            rels.append(target_rel)
        try:
            rels.append(os.path.relpath(cl_path, root).replace(os.sep, "/"))
        except ValueError:  # pragma: no cover — different drives (Windows)
            pass
        return rels

    def _fix_arm_verdict():
        """``(heal_mode, current_version)`` for THIS intent over the scan.

        Resolves doc_id first so AMBIGUOUS stays an envelope error instead of
        silently choosing one candidate to heal; conditions are the five of
        :func:`_crash_fix_verdict` (B2/B3 canon). An unresolvable op token
        refuses with ID_UNRESOLVED naming it — the fix branch still validates
        op targets even though base_version goes unchecked.
        """
        doc_matches = [(rel, result) for rel, result in scan.documents
                       if result.document is not None
                       and result.document.id == intent["doc_id"]]
        if len(doc_matches) > 1:
            host = _pick_host_document(scan, doc_matches, intent["ops"])
            if host is None:
                raise _GateError(
                    "AMBIGUOUS",
                    f"Identifier '{intent['doc_id']}' resolves to more than one "
                    f"document under root '{root}'; pick one candidate explicitly",
                    candidates=[rel for rel, _ in sorted(doc_matches)],
                )
            doc_pair = host
        elif doc_matches:
            doc_pair = doc_matches[0]
        else:
            doc_pair = None
        if doc_pair is None:
            return False, "0"
        doc = doc_pair[1].document
        assert doc is not None
        heal_mode, current_version = _crash_fix_verdict(doc, intent, scan, cl_path)
        if heal_mode:
            for op in intent["ops"]:
                identifier = (op["target"].get("element_id")
                              or op["target"].get("parent_id"))
                resolution = _resolve_within(
                    scan.by_id, scan.alias_map, identifier)
                if isinstance(resolution[0], str):
                    code, message = resolution[0], resolution[1]
                    raise _GateError(code, message,
                                     resolution[2] if len(resolution) > 2 else None)
        return heal_mode, current_version

    integrity = _check_integrity(root, corpus, scan, changelog=cl_path)
    heal_mode = False
    if integrity is not None:
        heal_mode, _ = _fix_arm_verdict()
        if not heal_mode:
            raise _GateError("INCONSISTENT", integrity["error"]["message"])
    stale = _check_freshness(root, corpus)
    if stale is not None:
        code = stale["error"]["code"]
        raise _GateError(code, stale["error"]["message"])

    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        raise _GateError("CLASS_MAP_INVALID", foreign_or_error["message"])

    # Gate 5: doc resolution — PARSE_ERROR first, then ID_UNRESOLVED (the
    # fix-arm verdict above already refused AMBIGUOUS with candidates).
    doc_id = intent["doc_id"]
    matches = [(rel, result) for rel, result in scan.documents
               if result.document is not None and result.document.id == doc_id]
    if not matches:
        blocking = [f for rel, result in scan.documents for f in result.findings
                    if f.code == "PARSE_ERROR"]
        if blocking:
            raise _GateError(
                "PARSE_ERROR",
                f"A file under root '{root}' carries a malformed metadata line "
                f"({blocking[0].message}); identifier '{doc_id}' does not "
                "resolve anywhere in the corpus and cannot be applied",
            )
        raise _GateError(
            "ID_UNRESOLVED",
            f"No document with identifier '{doc_id}' found under root '{root}' "
            "(exact-id resolution only; never a best-match)",
        )
    if len(matches) > 1:
        host = _pick_host_document(scan, matches, intent["ops"])
        if host is None:
            raise _GateError(
                "AMBIGUOUS",
                f"Identifier '{doc_id}' resolves to more than one document under "
                f"root '{root}'; pick one candidate explicitly",
                candidates=[rel for rel, _ in sorted(matches)],
            )
        rel_path, owning_result = host
    else:
        rel_path, owning_result = matches[0]
    doc = owning_result.document
    assert doc is not None

    # The integrity gate + fix-arm discriminator (S3c): re-asked here so a
    # plain tree runs the unchanged gate chain; on a healable crash state the
    # verdict was already proven by ``_fix_arm_verdict``.
    if not heal_mode:
        current_version = doc.version if doc.version not in (None, "") else "0"
    else:
        _heal_mode, current_version = _crash_fix_verdict(doc, intent, scan, cl_path)

    # Gate 5: ALREADY_APPLIED (D-S3-5/A) — the durable changelog record wins
    # over everything below it, INCLUDING a now-stale base_version and any
    # digest state: re-applying an already-applied intent never writes. The
    # scan looks for `intent <intent_id>` on markdown record lines only. By
    # construction the fix arm's condition 3 ("no record of this intent") can
    # never coexist with a hit here, so a plain complete second apply always
    # stays ALREADY_APPLIED and the fix path never shadows it.
    record_hits: list[str] = []
    needle = f"intent {intent['intent_id']}"
    if os.path.isfile(cl_path):
        with open(cl_path, encoding="utf-8") as fh:
            for line in fh:
                if needle in line and line.lstrip().startswith("-"):
                    record_hits.append(line.rstrip("\n"))
    if record_hits:
        raise _GateError(
            "ALREADY_APPLIED",
            f"Intent '{intent['intent_id']}' already appears in the changelog "
            f"record '{record_hits[0]}'; the change was applied before and is "
            "never re-applied",
        )

    # Gate 6+: per-op resolve / MULTI_DOC — in THIS order the tests pin it:
    # resolve-family refusals (ID_UNRESOLVED / MULTI_DOC_UNSUPPORTED) fire with
    # ANY digest value. The digest recompute (gate 7) then hashes the intent AS
    # DELIVERED together with its DECLARED precondition hashes — NOT freshly
    # recomputed source hashes — so a post-prepare TREE edit never flips the
    # digest (it is caught by the op-level hash gate 9 as STALE_PRECONDITION
    # instead, naming the changed element), while any INTENT-field mutation
    # still answers INTENT_MISMATCH. Prepare verifies declared==actual before
    # issuing its digest, so on an unedited tree both formulations agree.
    op_targets: list[tuple[str, object]] = []  # (identifier, element)
    elements: list[dict] = []
    preconditions: list[dict] = []
    for op in intent["ops"]:
        target = op["target"]
        identifier = target.get("element_id") or target.get("parent_id")
        element, owner_rel = _resolve_target_in_scan(scan, identifier)
        owning_doc_id = _owner_doc_id(scan, owner_rel)
        if owning_doc_id not in (None, doc_id):
            raise _GateError(
                "MULTI_DOC_UNSUPPORTED",
                f"Operation targets element '{identifier}' owned by document "
                f"'{owning_doc_id}', but the intent declares document "
                f"'{doc_id}': v1 supports exactly one document per intent",
            )
        elements.append(_element_entry(op, element))
        # Report entries mirror prepare's shape: the RESOLVED identity is the
        # key; the hash value is the intent's DECLARED one (identical to the
        # actual hash whenever prepare verified it, which the digest gate
        # above has just proven transitively).
        if "element_id" in target:
            preconditions.append(
                {"element_id": element.id,
                 "precondition_hash": op["precondition_hash"]})
        else:
            preconditions.append(
                {"parent_id": element.id,
                 "paragraph_ordinal": target["paragraph_ordinal"],
                 "precondition_hash": op["precondition_hash"]})
        op_targets.append((identifier, element))

    # Gate 7: the digest — intent as delivered + its DECLARED precondition
    # hashes, keyed by resolved identity exactly like prepare keys them;
    # compared BEFORE any version/precondition refusal so a flipped intent
    # always answers INTENT_MISMATCH naming both digests.
    recomputed = [{"element_id": p["element_id"], "hash": p["precondition_hash"]}
                  if "element_id" in p else
                  {"parent_id": p["parent_id"], "hash": p["precondition_hash"]}
                  for p in preconditions]
    fresh_digest = intent_digest(intent, recomputed)
    if fresh_digest != digest:
        raise _GateError(
            "INTENT_MISMATCH",
            f"The provided intent digest '{digest}' does not match the freshly "
            f"recomputed digest '{fresh_digest}' over the current source tree "
            "and the intent as delivered; the corpus or the intent changed "
            "since prepare ran",
        )

    # Gate 8: base_version — unconditional on the normal branch, exactly like
    # prepare's step 4 (the tests pin prepare refusing bv="99" on an
    # unversioned document). It sits AFTER the digest gate so every intent-field
    # mutation answers INTENT_MISMATCH; an already-applied intent whose document
    # moved on answered ALREADY_APPLIED above — the durable record wins. The
    # FIX branch EXEMPTS it entirely: the post-apply document already moved on,
    # ``_crash_fix_verdict`` proved the crash state from the stamp + fresh op
    # hashes instead (base_version "may or may not re-declare", target-task §fix).
    if not heal_mode and intent["base_version"] != current_version:
        raise _GateError(
            "STALE_PRECONDITION",
            f"base_version '{intent['base_version']}' does not match the "
            f"current document version '{current_version}'; the document "
            "changed since the intent was authored",
        )

    # Gate 9: op-level precondition re-check against the live source tree.
    for op, (_identifier, element) in zip(intent["ops"], op_targets):
        actual = subtree_hash(element)
        if actual != op["precondition_hash"]:
            raise _GateError(
                "STALE_PRECONDITION",
                f"Precondition hash of '{_identifier}' does not match the "
                f"source tree (expected '{op['precondition_hash']}', computed "
                f"'{actual}'): it changed since the intent was authored",
            )

    # WRITE phase begins here; from now on every internal error must still
    # leave zero partial state (the only window is between the two renames).
    applied_block: dict = {"changelog": os.path.relpath(cl_path, root).replace(os.sep, "/")}

    if heal_mode:
        # S3c fix path (idempotent completion): the document IS the post-apply
        # artifact already — NO rewrite, NO version bump. ONE changelog record
        # lands through the SAME atomic append helper (the file is created with
        # its H1 header when absent); v_before == v_after == the CURRENT
        # version because no bump happens on this branch; base_version went
        # unchecked at gate 8 and op hashes were proven fresh by the arm's
        # condition 5. Cache refresh follows D-S3-7 (ONLY when a cache existed
        # before). Audit mirrors the normal apply branch plus the write-path
        # UNCOMMITTED_DRIFT advisories.
        elements_field = ",".join(
            [(element.id if element is not None else "none")
             for (_identifier, element) in op_targets])
        summary_text = "; ".join(
            [_one_line_summary(op, resolved_id)
             for op, resolved_id in zip(intent["ops"],
                                        [(_e.id or "none")
                                         for (_i, _e) in op_targets])]
        ) or "applied"
        record = _changelog_record(intent["intent_id"], fresh_digest, doc_id,
                                   current_version, current_version,
                                   elements_field, summary_text)
        _append_changelog(cl_path, corpus, record)

        from .index import build_index_data, collect_files, write_index
        from .read import _iter_elements
        from .tree import parse_document

        cache_existed = os.path.isfile(_cache_file(root))
        cache_status = "absent"
        if cache_existed:
            files = collect_files(root)
            entries: list[tuple[str, dict]] = []
            for rel, file_digest in (files or {}).items():
                full = os.path.join(root, *rel.split("/"))
                try:
                    with open(full, encoding="utf-8") as fh:
                        text = fh.read()
                except OSError:
                    entries.append((rel, {"content_hash": file_digest,
                                          "doc_id": None, "ids": [],
                                          "replaces": []}))
                    continue
                parsed = parse_document(text, path=rel)
                if parsed.document is None:
                    entries.append((rel, {"content_hash": file_digest,
                                          "doc_id": None, "ids": [],
                                          "replaces": []}))
                    continue
                ids: list[str] = []
                replaces: list[str] = []
                for el in _iter_elements(parsed.document):
                    if el.id is not None:
                        ids.append(el.id)
                    replaces.extend(el.replaces)
                entries.append((rel, {"content_hash": file_digest,
                                      "doc_id": parsed.document.id,
                                      "ids": ids, "replaces": replaces}))
            write_index(root, build_index_data(root, corpus, entries))
            cache_status = "refreshed"

        extra = _reference_findings_with_dupes_for_doc(
            rel_path, owning_result, corpus, mapping, scan, foreign_or_error
        )
        findings = list(owning_result.findings) + extra
        drift_entries = _uncommitted_drift_findings(root, _drift_rel_paths(rel_path))
        audit_entries = [_audit_entry(f) for f in findings] + drift_entries
        unaddressed = sorted({f.code for f in findings if f.severity == "advisory"}
                             | {e["code"] for e in drift_entries})
        report = {
            "report_id": mint_report_id(),
            "corpus": corpus,
            "doc_id": doc_id,
            "doc_version_before": current_version,
            "doc_version_after": current_version,
            "elements": elements,
            "summary_lines": [
                _summary_line_applied(op, element)
                for (_identifier, element), op in zip(op_targets, intent["ops"])
            ][:SUMMARY_LINE_CAP],
            "audit": {"findings": audit_entries, "unaddressed": unaddressed},
            "preconditions": preconditions,
            "intent_digest": fresh_digest,
            "status": "applied",
        }
        return {
            "ok": True,
            "corpus": {"label": corpus, "root": root},
            "index": {"status": "fresh"},
            "report": report,
            "audit": audit_entries,
            # Slice S4a transport contract (heal arm): the document was NOT
            # rewritten on this branch — it never enters the manifest. Only
            # the completed changelog record lands (plus the refreshed cache
            # when a pre-existing cache existed before the write, D-S3-7/A).
            "changed_paths": [os.path.relpath(cl_path, root).replace(os.sep, "/")]
                             + ([_cache_rel()] if cache_status == "refreshed" else []),
            "applied": {
                "changed": 0,
                "changelog": os.path.relpath(cl_path, root).replace(os.sep, "/"),
                "cache": cache_status,
                "fix": "changelog-completed",
            },
        }

    target_full = os.path.join(root, *rel_path.split("/"))
    with open(target_full, encoding="utf-8") as fh:
        original_text = fh.read()

    rewriter = _DocRewriter(original_text, rel_path)
    plan = _plan_edits(rewriter, scan, intent, op_targets, _mint_override)

    # Overlap guard BEFORE any edit lands (oranges→apples ordering aside:
    # each op's ACTUAL touch interval compared over ORIGINAL line numbers;
    # inserts excluded). A parent merely containing a descendant is NOT an
    # overlap — only genuinely shared lines refuse (BLG-sess-docassist-pilot-2).
    for i in range(len(plan.spans_by_op)):
        for j in range(i + 1, len(plan.spans_by_op)):
            si, sj = plan.spans_by_op[i], plan.spans_by_op[j]
            if si is not None and sj is not None and _overlapping(si, sj):
                raise _GateError(
                    "INCONSISTENT",
                    f"Operations ops[{i}] and ops[{j}] touch overlapping line "
                    f"ranges ({si[0] + 1}-{si[1]} vs {sj[0] + 1}-{sj[1]}) of the "
                    "target document; contradictory edits refuse to apply as "
                    "one intent",
                )

    # Document metadata update (D-S3-4/A) on the SAME buffer, in canonical order.
    meta_idx = _find_doc_metadata_index(rewriter.lines, rewriter.doc_start)
    version_after = str(int(current_version) + 1)
    new_fields: dict[str, str] = {}
    if meta_idx is not None:
        parsed_fields = _parse_metadata_fields(rewriter.lines[meta_idx])
        if parsed_fields is None:
            raise _GateError(  # pragma: no cover — unreachable post-PARSE_ERROR
                "PARSE_ERROR",
                f"{rel_path} line {meta_idx + 1}: the document metadata line is "
                "malformed and cannot be safely rewritten",
            )
        new_fields.update(parsed_fields)
    if plan.doc_annotation is not None:
        # Document-targeted replace_annotation (BLG-sess-docassist-pilot-3):
        # the annotation edit folds INTO this single canonical rebuild, so
        # one line carries annotation + version bump + changelog stamp.
        new_fields["annotation"] = plan.doc_annotation
    new_fields["version"] = version_after
    new_fields["changelog"] = f"applied {intent['intent_id']}"
    ordered = {n: new_fields[n] for n in _DOC_FIELD_ORDER if n in new_fields}
    ordered.update({n: v for n, v in new_fields.items() if n not in ordered})
    rendered = _build_metadata_line(ordered)
    if meta_idx is not None:
        rewriter.replace_range(meta_idx, meta_idx + 1, [rendered])
    else:
        # No metadata line under the H1 yet: insert blank + rendered line
        # directly below it (canonical layout keeps the blank separator).
        rewriter.insert_after_line(rewriter.doc_start, ["", rendered])

    new_text = rewriter.serialize()
    _atomic_write_bytes(target_full, new_text.encode("utf-8"))

    # Changelog append (second atomic replace; the rename window to the above
    # is the S3c INCONSISTENT window).
    changed = len(new_text.encode("utf-8"))
    elements_field = plan.elements_field
    summary = plan.summary_text
    record = _changelog_record(intent["intent_id"], fresh_digest, doc_id,
                               current_version, version_after, elements_field,
                               summary)
    _append_changelog(cl_path, corpus, record)

    # Cache refresh ONLY when it existed before (D-S3-7/A); rebuild from the
    # post-write state using the same deterministic feed reindex uses.
    from .index import build_index_data, collect_files, write_index
    from .read import _iter_elements
    from .tree import parse_document

    cache_existed = os.path.isfile(_cache_file(root))
    cache_status = "absent"
    if cache_existed:
        files = collect_files(root)
        entries: list[tuple[str, dict]] = []
        for rel, file_digest in (files or {}).items():
            full = os.path.join(root, *rel.split("/"))
            try:
                with open(full, encoding="utf-8") as fh:
                    text = fh.read()
            except OSError:
                entries.append((rel, {"content_hash": file_digest, "doc_id": None,
                                      "ids": [], "replaces": []}))
                continue
            parsed = parse_document(text, path=rel)
            if parsed.document is None:
                entries.append((rel, {"content_hash": file_digest, "doc_id": None,
                                      "ids": [], "replaces": []}))
                continue
            ids: list[str] = []
            replaces: list[str] = []
            for el in _iter_elements(parsed.document):
                if el.id is not None:
                    ids.append(el.id)
                replaces.extend(el.replaces)
            entries.append((rel, {"content_hash": file_digest,
                                  "doc_id": parsed.document.id,
                                  "ids": ids, "replaces": replaces}))
        write_index(root, build_index_data(root, corpus, entries))
        cache_status = "refreshed"

    # Audit: post-apply parse + reference/duplicate findings of the TARGET doc.
    post_scan = scan_corpus(root, corpus)
    owning_post = next((result for rel, result in post_scan.documents
                        if rel == rel_path), owning_result)
    extra = _reference_findings_with_dupes_for_doc(
        rel_path, owning_post, corpus, mapping, post_scan, foreign_or_error
    )
    findings = list(owning_post.findings) + extra
    # S3c UNCOMMITTED_DRIFT advisories (D-S3-6=A): write path ONLY, never
    # blocking — appended after the document-scoped findings (the normal
    # apply branch joins prepare's and the fix branch's probes here too).
    drift_entries = _uncommitted_drift_findings(root, _drift_rel_paths(rel_path))
    audit_entries = [_audit_entry(f) for f in findings] + drift_entries
    unaddressed = sorted({f.code for f in findings if f.severity == "advisory"}
                         | {e["code"] for e in drift_entries})

    report = {
        "report_id": mint_report_id(),
        "corpus": corpus,
        "doc_id": doc_id,
        "doc_version_before": current_version,
        "doc_version_after": version_after,
        "elements": elements,
        "summary_lines": [
            _summary_line_applied(op, element)
            for (_identifier, element), op in zip(op_targets, intent["ops"])
        ][:SUMMARY_LINE_CAP],
        "audit": {"findings": audit_entries, "unaddressed": unaddressed},
        "preconditions": preconditions,
        "intent_digest": fresh_digest,
        "status": "applied",
    }
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "index": {"status": "fresh"},
        "report": report,
        "audit": audit_entries,
        # Slice S4a transport contract: exactly the files apply WROTE — target
        # document then changelog; the refreshed index cache joins at the end
        # ONLY when it existed before the write (D-S3-7/A refresh-only-if-
        # exists gate). The caller commits these paths atomically (README §5);
        # docassist itself never commits.
        "changed_paths": [rel_path,
                          os.path.relpath(cl_path, root).replace(os.sep, "/")]
                         + ([_cache_rel()] if cache_status == "refreshed" else []),
        "applied": {
            "changed": changed,
            "changelog": os.path.relpath(cl_path, root).replace(os.sep, "/"),
            "cache": cache_status,
        },
    }


def _apply_create_checked(root: str, corpus: str, intent: dict, digest: str,
                          class_map, corpus_roots, cl_path: str) -> dict:
    """Apply half of the create branch (slice S6/W2).

    Gate order per target-task §apply: integrity with the CREATE heal arm →
    cache gate → CLASS_MAP_INVALID → ALREADY_APPLIED (outranks everything
    below it) → DOC_ID_TAKEN → PATH_OCCUPIED (both skipped on the heal arm)
    → digest → base_version → declared hash. Normal apply writes TWO files
    atomically like the element path (the new document through ONE
    ``_atomic_write_bytes`` after ``os.makedirs`` of its parent, then the
    changelog record); the heal arm appends ONLY the missing record and
    refreshes a pre-existing cache when one existed. Every refusal above the
    write phase leaves NOTHING written anywhere. The schema/review gates ran
    already in :func:`_apply_checked` (create is not review-obligatory)."""
    rel = intent["path"]

    # Gate 3 (integrity) with the create heal arm — same shared helper, same
    # placement as the element path. The canonical create layout stamps
    # ADJACENT under the H1, so the scan sees it and the gate arms on the real
    # crash state exactly like for element intents — no gate-blind second ask.
    scan = scan_corpus(root, corpus)
    integrity = _check_integrity(root, corpus, scan, changelog=cl_path)
    heal_mode = False
    heal_version = None
    if integrity is not None:
        if os.path.exists(os.path.join(root, *rel.split("/"))):
            heal_mode, heal_version = _create_heal_verdict(
                root, cl_path, intent["doc_id"], rel, intent)
        if not heal_mode:
            raise _GateError("INCONSISTENT", integrity["error"]["message"])

    # Cache gate. On the heal arm it is SKIPPED too: the planted crash-state
    # tree legitimately carries whatever cache it had (a sibling-corpus test
    # fixture builds one over the whole root), and the create heal verdict is
    # proven from the SOURCE files alone — the element path instead relies on
    # its unchanged-file hashes passing the very same check.
    if not heal_mode:
        stale = _check_freshness(root, corpus)
        if stale is not None:
            raise _GateError(stale["error"]["code"],
                             stale["error"]["message"])

    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        raise _GateError("CLASS_MAP_INVALID", foreign_or_error["message"])

    # ALREADY_APPLIED — the durable record needle check, element logic reused
    # VERBATIM; it outranks every create-specific refusal below it.
    record_hits: list[str] = []
    needle = f"intent {intent['intent_id']}"
    if os.path.isfile(cl_path):
        with open(cl_path, encoding="utf-8") as fh:
            for line in fh:
                if needle in line and line.lstrip().startswith("-"):
                    record_hits.append(line.rstrip("\n"))
    if record_hits:
        raise _GateError(
            "ALREADY_APPLIED",
            f"Intent '{intent['intent_id']}' already appears in the changelog "
            f"record '{record_hits[0]}'; the change was applied before and is "
            "never re-applied",
        )

    op = intent["ops"][0]
    declared = op["precondition_hash"]

    if heal_mode:
        version = heal_version or "1"
    else:
        # Gates 6–7 (skipped on the heal arm: the document legitimately
        # exists there) ...
        _create_check_apply(root, corpus, intent)
        current_version = "0"

        # Gate 8: the digest — intent as delivered + the DECLARED create
        # preimage (element wording preserved verbatim).
        fresh_digest = intent_digest(intent, [{"path": rel, "hash": declared}])
        if fresh_digest != digest:
            raise _GateError(
                "INTENT_MISMATCH",
                f"The provided intent digest '{digest}' does not match the freshly "
                f"recomputed digest '{fresh_digest}' over the current source tree "
                "and the intent as delivered; the corpus or the intent changed "
                "since prepare ran",
            )

        # Gate 9: base_version must be "0" — a new document has no history.
        if intent["base_version"] != "0":
            raise _GateError(
                "STALE_PRECONDITION",
                f"base_version '{intent['base_version']}' does not match the "
                "current document version '0'; a new document has no version "
                "history (base_version must be '0')",
            )

        # Gate 10: declared precondition hash vs the path-absence twin.
        actual = create_document_precondition_hash(rel)
        if declared != actual:
            raise _GateError(
                "STALE_PRECONDITION",
                f"Precondition hash of '{rel}' does not match the source tree "
                f"(expected '{declared}', computed '{actual}'): the path is "
                "not free exactly as the intent declares",
            )
        version = current_version

    entry = {
        "change_kind": "create_document",
        "id": intent["doc_id"],
        "kind": "DOC",
        "label": intent["title"],
        "one_line": op.get("rationale") or f"creates document '{intent['title']}'",
    }
    elements = [entry]
    preconditions = [{"path": rel, "precondition_hash": declared}]
    if not heal_mode:
        fresh_digest = intent_digest(intent, [{"path": rel, "hash": declared}])

    def _refresh_existing_cache() -> str:
        """Rebuild the index cache ONLY when it existed before (D-S3-7/A),
        using the same deterministic feed reindex uses."""
        from .index import build_index_data, collect_files, write_index
        from .read import _iter_elements
        from .tree import parse_document

        if not os.path.isfile(_cache_file(root)):
            return "absent"
        files = collect_files(root)
        entries: list[tuple[str, dict]] = []
        for file_rel, file_digest in (files or {}).items():
            full = os.path.join(root, *file_rel.split("/"))
            try:
                with open(full, encoding="utf-8") as fh:
                    text = fh.read()
            except OSError:
                entries.append((file_rel, {"content_hash": file_digest,
                                           "doc_id": None, "ids": [],
                                           "replaces": []}))
                continue
            parsed = parse_document(text, path=file_rel)
            if parsed.document is None:
                entries.append((file_rel, {"content_hash": file_digest,
                                           "doc_id": None, "ids": [],
                                           "replaces": []}))
                continue
            ids: list[str] = []
            replaces: list[str] = []
            for el in _iter_elements(parsed.document):
                if el.id is not None:
                    ids.append(el.id)
                replaces.extend(el.replaces)
            entries.append((file_rel, {"content_hash": file_digest,
                                       "doc_id": parsed.document.id,
                                       "ids": ids, "replaces": replaces}))
        write_index(root, build_index_data(root, corpus, entries))
        return "refreshed"

    if heal_mode:
        # Crash completion: the stamped document IS the post-apply artifact —
        # NO rewrite, NO version bump. ONE changelog record lands through the
        # SAME atomic append helper; v_before == v_after == the moved-on
        # version; base_version stays unchecked. The record digest is
        # recomputed from the DECLARED create preimage (mirrors prepare's
        # healed report so the round trip carries one stable digest).
        fresh_digest = intent_digest(intent, [{"path": rel, "hash": declared}])
        summary_text = (f"created document '{intent['title']}' at {rel} — "
                        f"{op.get('rationale') or ''}").rstrip()
        record = _changelog_record(intent["intent_id"], fresh_digest,
                                   intent["doc_id"], version, version,
                                   intent["doc_id"], summary_text)
        _append_changelog(cl_path, corpus, record)
        cache_status = _refresh_existing_cache()

        findings: list = []
        drift_entries = _uncommitted_drift_findings(
            root, [os.path.relpath(cl_path, root).replace(os.sep, "/")])
        audit_entries = [_audit_entry(f) for f in findings] + drift_entries
        unaddressed = sorted({f.code for f in findings
                              if f.severity == "advisory"}
                             | {e["code"] for e in drift_entries})
        report = {
            "report_id": mint_report_id(),
            "corpus": corpus,
            "doc_id": intent["doc_id"],
            "doc_version_before": version,
            "doc_version_after": version,
            "elements": elements,
            "summary_lines": [
                _summary_line_applied(op, None) for op in intent["ops"]
            ][:SUMMARY_LINE_CAP],
            "audit": {"findings": audit_entries, "unaddressed": unaddressed},
            "preconditions": preconditions,
            "intent_digest": fresh_digest,
            "status": "applied",
        }
        return {
            "ok": True,
            "corpus": {"label": corpus, "root": root},
            "index": {"status": "fresh"},
            "report": report,
            "audit": audit_entries,
            "changed_paths": [os.path.relpath(cl_path, root).replace(os.sep, "/")]
                             + ([_cache_rel()] if cache_status == "refreshed"
                                else []),
            "applied": {
                "changed": 0,
                "changelog": os.path.relpath(cl_path, root).replace(os.sep, "/"),
                "cache": cache_status,
                "fix": "changelog-completed",
            },
        }

    # WRITE phase begins here; from now on every internal error must still
    # leave zero partial state.
    target_full = os.path.join(root, *rel.split("/"))
    doc_bytes = _create_doc_text(intent).encode("utf-8")
    os.makedirs(os.path.dirname(target_full), exist_ok=True)
    _atomic_write_bytes(target_full, doc_bytes)

    summary_text = (f"created document '{intent['title']}' at {rel} — "
                    f"{op.get('rationale') or ''}").rstrip()
    record = _changelog_record(intent["intent_id"], fresh_digest,
                               intent["doc_id"], "0", "1",
                               intent["doc_id"], summary_text)
    _append_changelog(cl_path, corpus, record)
    changed = len(doc_bytes)
    cache_status = _refresh_existing_cache()

    # Post-apply audit: the NEW document now exists — parse findings plus
    # advisory reference/duplicate findings through the same helper pattern.
    post_scan = scan_corpus(root, corpus)
    owning_post = next((result for r, result in post_scan.documents
                        if r == rel), None)
    extra = (_reference_findings_with_dupes_for_doc(
        rel, owning_post, corpus, mapping, post_scan, foreign_or_error)
        if owning_post is not None else [])
    findings = list(owning_post.findings) + extra if owning_post is not None \
        else list(extra)
    drift_entries = _uncommitted_drift_findings(root, _create_drift_rels(
        root, rel, cl_path))
    audit_entries = [_audit_entry(f) for f in findings] + drift_entries
    unaddressed = sorted({f.code for f in findings if f.severity == "advisory"}
                         | {e["code"] for e in drift_entries})

    report = {
        "report_id": mint_report_id(),
        "corpus": corpus,
        "doc_id": intent["doc_id"],
        "doc_version_before": "0",
        "doc_version_after": "1",
        "elements": elements,
        "summary_lines": [_create_summary_line(
            op, intent["title"], rel, op.get("rationale") or "")][:SUMMARY_LINE_CAP],
        "audit": {"findings": audit_entries, "unaddressed": unaddressed},
        "preconditions": preconditions,
        "intent_digest": fresh_digest,
        "status": "applied",
    }
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "index": {"status": "fresh"},
        "report": report,
        "audit": audit_entries,
        "changed_paths": [rel,
                          os.path.relpath(cl_path, root).replace(os.sep, "/")]
                         + ([_cache_rel()] if cache_status == "refreshed"
                            else []),
        "applied": {
            "changed": changed,
            "changelog": os.path.relpath(cl_path, root).replace(os.sep, "/"),
            "cache": cache_status,
        },
    }


def _create_drift_rels(root: str, rel: str, cl_path: str) -> list[str]:
    """Rel paths of the create post-apply drift probe: the new document plus
    the per-corpus changelog."""
    rels = [rel]
    try:
        rels.append(os.path.relpath(cl_path, root).replace(os.sep, "/"))
    except ValueError:  # pragma: no cover — different drives (Windows)
        pass
    return rels


def _cache_file(root: str) -> str:
    """Canonical cache file path (kept local to avoid a module-level cycle)."""
    from .index import cache_path

    return cache_path(root)


def _cache_rel() -> str:
    """Corpus-relative POSIX path of the on-demand index cache (S4a).

    Derived from :func:`docassist.index.cache_path` over a single-segment
    placeholder root, so the ``changed_paths`` transport manifest can never
    drift from the real cache location (D-S3-7/A refresh decision)."""
    from .index import cache_path

    absolute = cache_path("<placeholder>")
    base = os.path.dirname(os.path.dirname(absolute))  # strip <placeholder>/
    rel = os.path.relpath(absolute, base)
    return rel.replace(os.sep, "/")


def _summary_line_applied(op: dict, element) -> str:
    """Like :func:`_summary_line` but stated in the past tense for the report."""
    kind = op["op"]
    rationale = op.get("rationale") or ""
    if kind == "mint":
        return f"minted a new section ({op.get('label', '')}) — {rationale}".rstrip()
    if kind == "create_document":
        # Slice S6 (W2): create has no pre-existing element subject; the title
        # and path ride the intent top level (the op itself carries neither).
        head = "created document"
        return f"{head} — {rationale}".rstrip(" ")
    subject = f"'{element.label}'" if element is not None and element.label else (
        f"'{op['target'].get('element_id')}'"
    )
    verb = {
        "replace_body": "replaced the body of",
        "replace_annotation": "replaced the annotation of",
        "rename_label": "renamed",
        "delete": "deleted",
        "insert_after": "inserted after",
    }[kind]
    head = f"{verb} {subject}"
    return f"{head} — {rationale}".rstrip(" ")


class _EditPlan:
    """Resolved per-op edit descriptors plus the changelog elements field.

    ``spans_by_op`` holds ONE entry per op — the half-open ``[start, end)``
    interval of ORIGINAL (0-based) lines the op ACTUALLY TOUCHES, or ``None``
    for overlap-exempt positional ops: annotation → the element's metadata
    line, rename → its heading line, body → its body block (may be empty),
    delete → the FULL subtree span, DOCUMENT-targeted annotation → the
    document metadata line. The caller's overlap guard compares THESE, so
    containment (parent subtree over a descendant edit) never triggers a
    false refusal — only genuinely shared lines do (BLG-sess-docassist-pilot-2).
    """

    def __init__(self) -> None:
        self.spans_by_op: list[tuple[int, int] | None] = []
        self.elements_field: str = "none"
        self.summary_text: str = ""
        # BLG-sess-docassist-pilot-3: the annotation of a DOCUMENT-targeted
        # replace_annotation op, deferred to the D-S3-4/A document-metadata
        # rebuild so the document keeps EXACTLY ONE metadata line carrying
        # annotation + bumped version + changelog stamp (a separately
        # buffered rewrite left a second line the parser never read, while
        # the record claimed the version transition).
        self.doc_annotation: str | None = None


def _plan_edits(rewriter: "_DocRewriter", scan, intent: dict,
                op_targets: list, _mint_override) -> "_EditPlan":
    """Turn every op into concrete line-buffer actions (touch-checked).

    Every element-targeted op lands as ONE buffered action on the rewriter's
    original line indices; positional inserts (insert_after/mint) are exempt
    from the overlap guard. Per-op records ride ``plan.spans_by_op``: the
    half-open ``[start, end)`` interval of ORIGINAL lines the op ACTUALLY
    TOUCHES — annotation → its metadata line, rename → its heading line, body
    → its body block, delete → the FULL subtree span (it removes everything
    inside), DOCUMENT-targeted annotation → the document metadata line,
    positional → ``None`` — so the caller's guard refuses only ops genuinely
    touching the same lines, never a parent whose subtree merely CONTAINS a
    descendant edit (BLG-sess-docassist-pilot-2). Minted ids come from
    *_mint_override(taken)* when given, else :func:`docassist.mint.mint_id` with
    the FULL taken set (every
    live and alias id of the pre-apply scan); the minted id is appended to the
    buffer after each use so a second mint never repeats it. The changelog
    elements field lists the RESOLVED ids of every non-positional op in op
    order — mints contribute ``none`` by contract ("comma-joined ids or
    minted-none"). A document-targeted ``replace_annotation`` buffers NO
    rewrite of its own: its annotation lands on ``doc_annotation`` and folds
    into the D-S3-4/A document-metadata rebuild (BLG-sess-docassist-pilot-3,
    see :attr:`_EditPlan.doc_annotation`).
    """
    plan = _EditPlan()
    field_tokens: list[str] = []
    summaries: list[str] = []
    for op, (_identifier, element) in zip(intent["ops"], op_targets):
        kind = op["op"]
        target = op["target"]
        if kind in ("insert_after", "mint"):
            parent_id = target["parent_id"]
            ordinal = target["paragraph_ordinal"]
            walk = walk_alias(scan.alias_map, scan.by_id, parent_id)
            parent_element = walk.final[0] if walk.final is not None else None
            if parent_element is None:  # pragma: no cover — resolved earlier
                raise _GateError(
                    "ID_UNRESOLVED",
                    f"No element with identifier '{parent_id}' found under root",
                )
            taken = set(scan.by_id.keys()) | set(scan.alias_map.keys())
            if _mint_override is not None:
                new_id = _mint_override(taken)
            else:
                new_id = mint_id("element", taken)
            taken.add(new_id)  # two mints in one intent must differ
            heading_idx = rewriter.heading_line_of(parent_element.line)
            span = rewriter.locate_by_line(heading_idx)
            paras = _paragraph_ranges(rewriter.lines, span[0] + 1, span[1])
            anchor_idx = _insert_anchor(rewriter.lines, span, paras, ordinal)
            block = [f"## {op['label']}"]
            # BLG-sess-docassist-pilot-4: an absent annotation renders NO
            # field (bare '@id' line — the legal annotation-less state),
            # never '@annotation: ' with an empty value (a PARSE_ERROR the
            # read path cannot resolve). label is schema-required now.
            meta_fields = [f"@id: {new_id}"]
            if op.get("annotation"):
                meta_fields.append(f"@annotation: {op['annotation']}")
            block.append("<!-- " + " | ".join(meta_fields) + " -->")
            body_paras = _split_paragraphs(op.get("body", ""))
            if body_paras:
                # Canonical block shape: heading, metadata line, blank, then
                # paragraphs separated by blanks — NO trailing blank. The one
                # blank separator that ORIGINALLY followed the anchor point is
                # CONSUMED by the insertion (tests pin byte-exact windows where
                # the inserted body abuts the following paragraph), so the
                # surrounding layout keeps exactly one visual separation.
                block.append("")
                for i, para in enumerate(body_paras):
                    if i:
                        block.append("")
                    block.extend(para)
            rewriter.insert_after_line(anchor_idx, block,
                                       consume_blank=True)
            plan.spans_by_op.append(None)  # positional insert: overlap-exempt
            field_tokens.append("none")
            summaries.append(_one_line_summary(op, new_id))
            continue

        # Element-targeted kinds: locate the heading line through the tree.
        h_idx = (element.line or 1) - 1
        span = rewriter.locate_by_line(h_idx)
        meta_idx = _element_meta_index(rewriter.lines, h_idx)
        resolved_token = (element.id if element is not None else None) or "none"

        if kind == "replace_body":
            body_start, body_end = _body_block_bounds(rewriter.lines, h_idx,
                                                      meta_idx, span[1])
            # Touch = the body block itself; an empty block never overlaps.
            plan.spans_by_op.append((body_start, body_end))
            flat: list[str] = []
            for para in _split_paragraphs(op.get("body", "")):
                flat.extend(para)
                flat.append("")
            # The canonical block ends WITH a trailing blank line: exactly one
            # separator always sits between the new body and the next heading
            # (or end of file), mirroring every untouched element's shape.
            rewriter.replace_range(body_start, body_end, flat)
            field_tokens.append(resolved_token)
        elif kind == "replace_annotation":
            if element is not None and element.kind == "document":
                # BLG-sess-docassist-pilot-3: the document's metadata line is
                # ALREADY rewritten by the D-S3-4/A rebuild below (version
                # bump + @changelog stamp). Buffering a second rewrite of the
                # same line serialized TWO metadata lines, and the parser —
                # first line only — kept seeing the unbumped annotation-edit
                # line while the record claimed the v{n}->v{n+1} transition.
                # The annotation therefore rides the rebuild as an override.
                plan.doc_annotation = op["annotation"]
                doc_meta_idx = _find_doc_metadata_index(rewriter.lines,
                                                        rewriter.doc_start)
                # Touch = that single document metadata line (None when the
                # document has none — the D-S3-4/A rebuild owns insertion).
                plan.spans_by_op.append(
                    None if doc_meta_idx is None
                    else (doc_meta_idx, doc_meta_idx + 1))
            else:
                if meta_idx is None:  # pragma: no cover — fixture trees carry one
                    raise _GateError(
                        "INCONSISTENT",
                        "Element metadata line missing; annotation replacement needs "
                        "an existing metadata line",
                    )
                fields = _parse_metadata_fields(rewriter.lines[meta_idx])
                if fields is None:  # pragma: no cover — unreachable post-PARSE_ERROR
                    raise _GateError(
                        "PARSE_ERROR",
                        f"{rewriter.rel_path} line {meta_idx + 1}: element metadata "
                        "line is malformed and cannot be safely rewritten",
                    )
                fields["annotation"] = op["annotation"]
                ordered = {n: fields[n] for n in _DOC_FIELD_ORDER if n in fields}
                ordered.update({n: v for n, v in fields.items() if n not in ordered})
                # Touch = ONLY the element's metadata line — never the whole
                # subtree span (BLG-sess-docassist-pilot-2: a parent merely
                # containing this descendant is not a conflict).
                plan.spans_by_op.append((meta_idx, meta_idx + 1))
                rewriter.replace_range(meta_idx, meta_idx + 1,
                                       [_build_metadata_line(ordered)])
            field_tokens.append(resolved_token)
        elif kind == "rename_label":
            level = len(_HEADING_LINE_RE.match(rewriter.lines[h_idx]).group(1))
            # Touch = only the heading line itself.
            plan.spans_by_op.append((h_idx, h_idx + 1))
            rewriter.replace_range(h_idx, h_idx + 1,
                                   ["#" * level + " " + op["label"]])
            field_tokens.append(resolved_token)
        elif kind == "delete":
            start, end = span
            # delete keeps its FULL span: it removes everything inside.
            plan.spans_by_op.append(span)
            rewriter.remove_range(start, end)
            field_tokens.append(resolved_token)

        summaries.append(_one_line_summary(op, resolved_token))

    plan.elements_field = ",".join(field_tokens) if field_tokens else "none"
    plan.summary_text = "; ".join(summaries) if summaries else "applied"
    return plan


def _split_paragraphs(body: str) -> list[list[str]]:
    """Split op body text into paragraph line-lists on blank lines."""
    paragraphs: list[list[str]] = []
    chunk: list[str] = []
    for line in (body or "").split("\n"):
        stripped = line.rstrip()
        if not stripped.strip():
            if chunk:
                paragraphs.append(chunk)
                chunk = []
            continue
        chunk.append(stripped)
    if chunk:
        paragraphs.append(chunk)
    return paragraphs


def _element_meta_index(lines: list[str], heading_idx: int) -> int | None:
    """Index of the element's metadata line below *heading_idx*, else None."""
    from .metadata import is_metadata_candidate

    nxt = heading_idx + 1
    if nxt < len(lines) and is_metadata_candidate(lines[nxt]):
        return nxt
    return None


def _body_block_bounds(lines: list[str], heading_idx: int,
                       meta_idx: int | None, span_end: int) -> tuple[int, int]:
    """Half-open ``[start, end)`` bounds of the body block below a heading.

    Starts right after the metadata line (or heading when absent) and ends at
    the span end trimmed of trailing blank lines (they are regenerated).
    """
    start = (meta_idx + 1) if meta_idx is not None else heading_idx + 1
    end = span_end
    while end > start and not lines[end - 1].strip():
        end -= 1
    return start, end


def _insert_anchor(lines: list[str], span: tuple[int, int],
                   paras: list[tuple[int, int]], ordinal: int) -> int:
    """Line index AFTER which the inserted block lands for *ordinal*.

    Ordinal 0 = directly after the parent's metadata line (or heading);
    ordinal k = after paragraph k; beyond the last paragraph = after the
    parent's last content line. The anchor is ALWAYS a non-blank structural
    line (paragraph text or structure): the canonical layout puts ONE blank
    separator INSIDE the inserted block's trailing edge instead of relying on
    an existing gap, so insertions are byte-exact regardless of how many
    blanks surrounded the anchor originally.
    """
    heading_idx = span[0]
    meta_idx = _element_meta_index(lines, heading_idx)
    if ordinal == 0:
        return meta_idx if meta_idx is not None else heading_idx
    if ordinal < len(paras):
        return paras[ordinal][1] - 1
    # Past-the-end ordinal: after the parent's last non-blank line within its
    # span (never past the next heading).
    end = span[1]
    while end - 1 > heading_idx and not lines[end - 1].strip():
        end -= 1
    return end - 1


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


__all__ = ["SUMMARY_LINE_CAP", "apply", "prepare"]
