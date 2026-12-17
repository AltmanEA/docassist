# Project Concept: Documentation Assistant

id: project-concept
Version: 0.7.0
Status: active
Abstraction: conceptual
changelog-path: CHANGELOGS/project-concept.changes.md

---

## 1. Purpose

This project builds an assistant that helps AI agents read and edit project documentation. The assistant operates on the meaning-bearing elements of a document, not on lines. The documentation model is designed for machine consumption first: an agent with a limited context must be able to find, read, and change exactly the part it needs.

The project is not a text generator and not a human-facing writing tool. Its value is navigability, addressability, and edit precision. The governed corpus is consumed by AI agents; it has no human audience. Operator communication is conversation, not documentation.

## 2. The problem

Linear documents force an agent to read a whole file or a line range. Cross-references point to heading text and break when a heading is renamed. Edits shift line numbers and make review coarse. Terminology drifts across documents. The result is wasted context, fragile links, and expensive review.

## 3. The model

Documentation is a tree of addressable elements:

- **Document** — the root; its title is the root label, not a separate section.
- **Level-1 section** — the first section level below the root.
- **Level-2 section** — the second section level below the root.
- **Paragraph** — a leaf.

Relative to the root, the first section level is level 1. In Markdown, the document title is the `#` heading (the root label); level-1 sections are `##`; level-2 sections are `###`. The model names levels relative to the root, not by absolute Markdown depth.

A document has exactly two section levels. Deeper structure is expressed by splitting into documents, not by adding heading levels. Lists, tables, code blocks, and quotations are leaf content inside a section; they are not separate elements.

### 3.1 Scope classes

A document belongs to exactly one scope class. The class decides which rules apply. It is derived from the document's location, never stored as a separate field.

- **Governed** — normative specifications, rules, protocols, and the glossary. The full model applies.
- **Decision record** — a decision with its context, alternatives, and consequences. Every record states the decision, the alternatives considered, the consequences, and its source (date and session or commit). The model applies in a light regime: stable identifiers and references, not a mandatory annotation on every element.
- **Exempt** — changelogs and generated reference documents. The structural model does not apply; their own format governs. Exemption concerns structure only: a changelog still names the affected element identifiers (§9), which is a content rule. A changelog reference is historical and need not resolve to a current element.
- **Free-form** — working notes. Outside the documentation corpus.

The manifest exposes the class as a derived field. Moving a document between locations changes its class; this is an explicit act.

## 4. Principles

### 4.1 Hierarchical structure

Every document has the same shape: document → level-1 sections → level-2 sections → paragraphs. The shape is predictable, so an agent can navigate any document without a per-document map.

### 4.2 Annotations

Every element above paragraph level carries an annotation: a short meta-description of the element's purpose. An annotation answers "what is this element for and what question does it answer", not "what does it contain". Paragraphs carry no annotation.

The annotation belongs to the element as its property. How it is carried — syntax, inline form, or a derived index — is an implementation decision.

An annotation locates; the element body answers. An annotation is never quoted as the answer without opening the element. A stale annotation is a defect, but structural audit cannot detect staleness: it is an accepted risk, reduced by the rule that an edit of the body includes a check of the annotation. An annotation that only restates its heading is a defect; it is rewritten to state the element's scope or what it does not cover.

### 4.3 Element-based reading and editing

Reading and editing are addressed to elements, not to lines. An agent reads an element's annotation, decides whether to open it, and reads or changes only that element. Line numbers are never an address.

A logical update may touch several elements, but it remains one atomic change. The element is the unit of meaning and the unit of edit, not the unit of commit.

### 4.4 Element-based references

Cross-references point to elements of the hierarchy, not to lines. A reference remains valid when the target's heading text changes. References target structural elements (document, level-1 section, level-2 section); paragraphs and leaf blocks are not reference targets.

### 4.5 Technical English for AI agents

The governed documentation corpus is written in technical English. English is the single source of truth: there is no parallel translated corpus and no translation drift.

"Technical English" is a style contract, not a language preference: short sentences; one claim per paragraph; explicit modality (MUST, SHOULD, MAY); one canonical term per concept; no idioms, marketing prose, or pronouns with an unclear referent.

### 4.6 Glossary

The documentation contains a glossary that defines the project's terms and fixes the controlled vocabulary. Each term is an addressable element. A glossary entry links to the element that elaborates the term; the first mention of a term in a document should link to the glossary entry. Canonical terms, synonyms, and deprecated forms are recorded; deprecated terms do not appear in new text.

Russian is used for operator communication in chat, not stored in the documentation corpus.

### 4.7 Corpus identity

Every document belongs to exactly one corpus. The corpus is derived from the document's location and is never stored in the document. The assistant returns the corpus label in every read and write response, derived from the path, so an agent sees the corpus before opening the element.

A reference from one corpus to another is a structural defect reported by the advisory audit. Moving a document between corpora is an explicit operator action recorded in both changelogs. The corpus is not a scope class: the scope class decides which rules apply to a document; the corpus decides whose system the document describes.

### 4.8 Levels of decision

Principles, architectural decisions, and implementation decisions form an axis of decision maturity. The axis is orthogonal to the abstraction level and to the scope class. It is a reading order, not a document property.

The axis is never stored as a document field and is never chosen by an agent. It is expressed by a document's sections and annotations. A derived reading order may narrow the annotation tree when it demonstrably reduces the read; otherwise the axis is decorative and is not introduced. A document that spans levels is normal: each level is a level-1 section.

### 4.9 Element metadata and rank

Every unit of information in the governed corpus carries its own self-contained metadata block under its own heading. Content under a level-2 heading gets its own block; an element never inherits or merges metadata from the document frontmatter or from its parent heading. The block is minimal by norm: an identifier, one annotation sentence, and aliases when needed. Fields stating importance, priority, or rank MUST NOT appear in the block. A missing block is a structural advisory finding; the corpus is completed incrementally through the ordinary approval cycle, not in a bulk-migration window. The block travels with the element across split, merge, and move; derived ancestor chains and location-derived fields are recomputed. (Consensus `sess-meta-principles`, 2026-12-17; carrier precedent: the inline metadata line of decision D2-A, `sess-impl-design-2`.)

Significance rank is a derived value, never a stored field: it exists in no metadata line, no frontmatter, and no manifest entry. The rank of an element is a deterministic function of observable carrier properties — type, scope class, location, status, and artifact provenance. Authors never assign rank. The taxonomy is a provenance chain: corpus normative principles over architectural decisions over Council consensi over in-corpus history; archived material is history only (§9). Session remarks and artifacts outside the governed corpus carry no rank at all — an observable class with no authority. A revoked decision loses authority immediately through its formal status (rank-follows-revocation), without waiting for index synchronization.

The model uses rank as a reading orientation (where to start, what to read in full), never as a conflict-resolution ground. Conflicts between documents are resolved by the Content Authority and Precedence rule (the section of that name in `documentation-rules`), which remains the sole owner of precedence order; this section links to it and restates none of its body. When the derived rank is underivable for an element, the element takes the lowest rank and an advisory finding; the degraded rule never demotes live governed documents. A model MUST show the rank it applied; a silent choice between sources is prohibited, and unresolved uncertainty escalates. Claims of rank benefit (early exit, cheaper conflict resolution) are stated as a model, not a measurement, until measured on real agent routes under the D2-A evidence standard.

### 4.10 Actors and write authority

Three actors act without substitution. The agent forms the intent of a change. The operator approves the meaning. The assistant applies the change mechanically and preserves integrity. A Council session produces a decision; its document worker formulates the content and the intent of the change; neither writes the governed corpus.

The assistant is the only writer of the governed corpus. All file-level operations on the corpus pass through the assistant; a direct file write is an act outside the model and is visible as such. Low-level file work means reading and writing bytes, parsing, merging, minting identifiers and aliases, splitting and merging elements, re-indexing, resolving references, and computing a diff. Deciding what to change, wording the content, and approving the meaning are not low-level file work.

## 5. Design consequences

The principles imply the following invariants:

- **Stable identity.** Every structural element has an identifier that does not depend on its heading text. The heading is a label; the identifier is the address. Renaming a heading does not break references. Identifiers are corpus-global and immutable, contain no document path, and are minted only by tooling or the operator; an agent copies them from the derived index. A split or merge keeps element identifiers and retires a document identifier through an alias; a retired element identifier resolves through its alias. An identifier that does not resolve is an explicit failure, never a best-match.
- **Self-containment.** Every element is readable in isolation. An element does not rely on "as stated above" or on an ambiguous pronoun; it uses a reference instead. This is what makes element-based reading safe.
- **Retrieval-oriented annotation.** An annotation states the element's scope and may state what the element does not cover. It does not retell the content.
- **Single source of truth.** Annotations, definitions, and references live with the elements they describe. Any index is derived, never authoritative. Documentation is authoritative for what the system should be; code is authoritative for what it is. A divergence is a defect recorded as a decision record; the divergence register is a derived view, not a separate file.
- **Document-level versioning.** The document is the versioning unit. Elements are not versioned separately; a changelog entry names the affected element identifiers. A move between documents is recorded in the changelogs of both source and destination.
- **Advisory structural verification.** Missing annotations, dangling references, duplicate identifiers, depth violations, and terms without entries are detected structurally. Findings are advisory and never block an edit. The operator reads the findings at each approval; a finding that is not addressed is recorded in the change report. Stale annotations and divergence from code are outside structural detection; they are accepted risks.
- **Topological corpus.** Corpus membership is derived from location and returned as a label; it is never stored in the document.
- **Reading order, not classification.** Decision levels are expressed by sections and annotations; no third stored axis exists.
- **Single write path.** The assistant is the only writer of the governed corpus; a direct write is outside the model.

## 6. Reading and editing model

**Reading** follows progressive disclosure: the agent reads the annotation tree, opens only the branches it needs, and fetches a single element when the annotation is not enough. The annotation locates; the element answers. The cost of a typical read is proportional to the elements used, not to the file size. Every response labels the element's corpus and identity, both derived from location, so an agent can verify that it received the intended element from the intended corpus.

**Editing** targets an element. The assistant preserves reference integrity: a changed heading label does not change the element's identity, and inbound references remain valid. Element addressing is a reading and review contract; the write operation targets the element's text and preserves its identity. A change report lists the affected elements by identifier and annotation, not by line range. The assistant is the only writer; the operator approves the meaning before the change is applied.

**Review** is element-based: the reviewer sees which elements changed and what each element is for. This keeps review meaningful even when the diff is large.

## 7. Language and style

The governed corpus is English-only. The style contract is part of the model, not a matter of taste:

- one canonical term per concept;
- short sentences and short paragraphs;
- explicit modality;
- no idioms, metaphors, or marketing language;
- no deictic references ("above", "below", "the previous section") in place of links;
- no pronouns with an unclear referent.

The style contract governs prose. Tables and matrices are exempt: they may repeat a canonical term in cells and are not subject to one-claim-per-paragraph.

The first mention of a controlled term in a document body marks the term with a `<dfn>` element (`<dfn>term</dfn>`): single-line, no attributes, no nested markup; the mark is the term-usage marker for structural audit. A malformed mark is a structural finding. Marks are scanned in section bodies only: code spans and blocks are excluded; tables are exempt; headings and annotations are not scanned.

Inline HTML in the governed corpus is limited to a whitelist; the first version allows only the `<dfn>` element.

Operator-facing communication remains Russian. It is conversation, not documentation, and is not stored in the corpus.

## 8. Glossary model

The glossary is the controlled vocabulary of the project and the single source of term definitions.

- Each term is an addressable element with a stable identifier.
- A term entry carries its canonical form, definition, and status (canonical, synonym, deprecated).
- Term usages are marked with the `<dfn>` element (§7); backlinks from a term entry to the elements that mark it are derived from the marks, not maintained by hand.
- The first mention of a controlled term in a document body should carry the `<dfn>` mark; a missing mark is an advisory practice, not a structural requirement. Matching is exact and case-insensitive against the canonical and synonym forms of glossary entries; alternative word forms are recorded as synonyms, never inferred.
- A `<dfn>` mark whose text matches no glossary entry is a structural defect (advisory in the first version); a missing mark is not. An unmarked term usage cannot be detected deterministically and is outside structural detection (accepted limitation).
- Deprecated terms are recorded but not used in new text.
- In an English-only corpus, Russian equivalents are not part of the corpus; they may appear only in operator conversation.

## 9. Authority and lifecycle

- Every document has an identifier, a version, a status (active, draft, archive), and a changelog.
- The document is the versioning unit; element changes roll up into the document version.
- The changelog names the affected element identifiers. A human-readable change report (identifier, label, one-line description) is derived from it and is not a second source.
- Documentation is authoritative for what the system should be; code is authoritative for what it is. The corpus has no parallel translated copy.
- A divergence between documentation and code is a defect, not a second source of truth. It is recorded as a decision record; the divergence register is a derived view.
- Archived documents are history, never current authority.
- Corpus membership is derived from location and returned as a label; the assistant is the only writer of the governed corpus.

## 10. What the assistant does

At the level of principles, the assistant:

- builds and refreshes the element tree from the documentation;
- classifies documents by scope class;
- exposes the annotation tree for cheap navigation;
- resolves an identifier through the derived index;
- fetches a single element on request;
- edits a single element while preserving reference integrity;
- detects structural defects (missing annotation, dangling reference, duplicate identifier, depth violation, term without an entry);
- reports changes at element granularity;
- labels the corpus and identity of every element in a response;
- applies an approved change atomically and reports it by element identifiers and corpus.

Storage format, parsing, indexing, user interface, and algorithms are explicitly out of scope for this concept.

## 11. Effectiveness criteria

The model is effective when it wins on a representative polygon against the current system on the same tasks and the same corpus copy. The comparison covers:

- reading cost: tokens per typical question;
- correctness: the share of correct answers;
- review cost: elements and tokens per changed set;
- structural defects: dangling references, duplicate identifiers, missing annotations;
- upkeep cost: tokens spent on annotations and identifiers;
- scale: the corpus size at which the model must win.

Element size bounds are set at implementation. Until then, an element-sized read is conditional on that budget. Numeric thresholds are set at the pilot, after the baseline measurement.

## 12. Relationship to the current model

This concept replaces the current Spec + Guide model for the project's documentation at cutover:

- the corpus is English-only; Russian guides are retired;
- the line is not the primary unit; structural limits, defined at implementation, replace line limits;
- heading anchors are not reference addresses; stable element identifiers are;
- the manifest becomes a derived index of elements, not the primary navigation surface.

Adoption is staged and does not create dual norms in the live corpus:

- until the first version exists, the project uses the current system unchanged;
- the first version — the model plus the minimal tooling capabilities — is validated on a test polygon: a copy of the real corpus plus stress cases;
- on success against the §11 criteria, the switch is atomic: the validated copy becomes the corpus, and the old corpus is archived for rollback;
- the operator decides on success; no new approval gate is introduced.

The framework corpus under `.council/` is the framework's own documentation and remains governed by its own rules until a separate migration decision. The migration of existing project documents is a separate session. Coexistence with the framework corpus lasts only until a separate migration decision; that decision is revisited explicitly rather than left as a default. One deployment serves one active corpus; a second corpus is never a second norm. This document defines the target, not the migration mechanics.

## 13. Non-goals

- implementation of storage, parsing, tooling, user interface, or algorithms;
- human-oriented guides and translations;
- per-element versioning;
- a divergence register stored as a separate file (the register is a derived view);
- new approval gates or new state files. The project's approval and commit-audit principles remain in force.

## 14. Risks and trade-offs

- **Semantic correctness.** Structural audit cannot verify meaning. The only semantic control is operator judgment at approval; the corpus is not verified beyond that.
- **Annotation error propagation.** A wrong or incomplete annotation can keep the answering element unopened; the failure surfaces as "the corpus has no answer".
- **Ignored advisory findings.** Advisory findings never block; if they are not read at approval, structural defects accumulate silently.
- **Annotation drift.** A stale annotation misleads more than no annotation. Structural audit detects a missing annotation, not a stale one. Mitigation: an edit of the body includes a check of the annotation; an annotation that only restates its heading is rewritten. Staleness remains an accepted risk.
- **Identity overhead.** Identifiers must be maintained. Mitigation: only structural elements carry identifiers; paragraphs and leaf blocks do not. Splits and merges keep element identifiers and retire document identifiers through aliases.
- **Depth cap.** Two levels force document splits. Mitigation: split along coherent topic boundaries; a split is cheaper than an unpredictable tree.
- **Scope drift.** Applying the full model to exempt documents buys discipline without value. Mitigation: scope classes.
- **Divergence with code.** Documentation and code answer different questions. Mitigation: documentation states intent, code states behavior, and a divergence is recorded as a decision record.
- **Link maintenance.** Stable identifiers reduce breakage but do not eliminate it. Mitigation: dangling references are audited.
- **Silent wrong-corpus citation.** A free-text answer can cite the wrong corpus when no identifier is involved. Mitigation: the corpus label in every response and the corpus of each changed element in the change report. The risk is reduced, not eliminated.
- **Bypassing the assistant.** A direct file write is technically possible. Mitigation: the read and write interface is faster and safer than a direct edit, and the commit audit makes a bypass visible.
- **Decorative level axis.** A derived level order that does not shorten the read misleads. Mitigation: the axis is optional and is kept only when it demonstrably reduces the read.

## 15. Deferred decisions

The following are implementation decisions for a separate session:

- the carrier and exact syntax of annotations;
- element size bounds;
- the format of element identifiers and the minter interface;
- the format and derivation of the element index;
- the read and write interface, including the response envelope (corpus, identifiers, version, error code);
- the derivation of the optional level reading order;
- the concrete metric thresholds and the polygon layout;
- tooling and workflow integration;
- the migration plan for existing documents.

## 16. Rank derivation table (informative)

Implementation-adjacent elaboration of §4.9 (deferred item, §15); it states no new principle and is not part of the approved principles body. The rank of an element is the tier of its carrier's first matching row. (Consensus `sess-meta-principles`, D-M-2.)

| # | Type | Scope class | Location | Status | Provenance | Rank tier |
|---|------|-------------|----------|--------|------------|-----------|
| 1 | any | free-form | outside the governed corpus (`sessions/`, operator dialog archive) | any | any | no rank — observable class without authority |
| 2 | spec | governed | corpus | active | carrier of project-wide principles or the operator's Documenter principles | T1 — corpus normative principles |
| 3 | spec | governed | corpus | active | architectural decision | T2 — architectural decisions |
| 4 | spec, decision record | governed, decision record | corpus | active | adopted Council consensus | T3 — Council consensi |
| 5 | guide | governed | corpus | active | derivative of a pinned spec | the tier of the pinned spec, never above it |
| 6 | any | exempt | corpus | any | generated reference, changelog | T4 — in-corpus history |
| 7 | any | governed | corpus | archive | any | T4 — in-corpus history, history-only (§9); rank-follows-revocation |
| 8 | any | any | any | any | any (undeterminable) | lowest tier + advisory finding (degraded mode, §4.9) |

Notes: `draft` status carries the tier of its class — status moves a document only through archive. An operator act is a provenance marker on rows 2–4, not a tier of its own (§4.9); residual conflicts are escalated to the Content Authority and Precedence rule in `documentation-rules` (§4.9 linkage).

Follow-up notes (open, `sess-meta-principles` §4): (a) the post-cutover source of the T1 carrier set (`docs/` vs `.council/docs/`) is open until the §12 cutover decision — dual-norm risk (Rel Q1); (b) whether rank appears on the operator approval surface is deferred to a pilot; (c) the reference route class for the D2-A-standard benefit measurement (link-follow vs conflict-heavy) is an input to a future measurement.
