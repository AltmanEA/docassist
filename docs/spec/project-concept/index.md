# Project Concept: Documentation Assistant

id: project-concept
Version: 0.1.0
Status: active
Abstraction: conceptual
changelog-path: CHANGELOGS/project-concept.changes.md

---

## 1. Purpose

This project builds an assistant that helps AI agents read and edit project documentation. The assistant operates on the meaning-bearing elements of a document, not on lines. The documentation model is designed for machine consumption first: an agent with a limited context must be able to find, read, and change exactly the part it needs.

The project is not a text generator and not a human-facing writing tool. Its value is navigability, addressability, and edit precision.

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

## 4. Principles

### 4.1 Hierarchical structure

Every document has the same shape: document → level-1 sections → level-2 sections → paragraphs. The shape is predictable, so an agent can navigate any document without a per-document map.

### 4.2 Annotations

Every element above paragraph level carries an annotation: a short meta-description of the element's purpose. An annotation answers "what is this element for and what question does it answer", not "what does it contain". Paragraphs carry no annotation.

The annotation belongs to the element as its property. How it is carried — syntax, inline form, or a derived index — is an implementation decision.

### 4.3 Element-based reading and editing

Reading and editing are addressed to elements, not to lines. An agent reads an element's annotation, decides whether to open it, and reads or changes only that element. Line numbers are never an address.

A logical update may touch several elements, but it remains one atomic change. The element is the unit of meaning and the unit of edit, not the unit of commit.

### 4.4 Element-based references

Cross-references point to elements of the hierarchy, not to lines. A reference remains valid when the target's heading text changes. References target structural elements (document, level-1 section, level-2 section); paragraphs and leaf blocks are not reference targets.

### 4.5 Technical English for AI agents

The governed documentation corpus is written in technical English. English is the single source of truth: there is no parallel translated corpus and no translation drift.

"Technical English" is a style contract, not a language preference: short sentences; one claim per paragraph; explicit modality (MUST, SHOULD, MAY); one canonical term per concept; no idioms, marketing prose, or pronouns with an unclear referent.

### 4.6 Glossary

The documentation contains a glossary that defines the project's terms and fixes the controlled vocabulary. Each term is an addressable element. A glossary entry links to the element that elaborates the term; the first mention of a term in a document links to the glossary entry. Canonical terms, synonyms, and deprecated forms are recorded; deprecated terms do not appear in new text.

Russian is used for operator communication in chat, not stored in the documentation corpus.

## 5. Design consequences

The six principles imply the following invariants:

- **Stable identity.** Every structural element has an identifier that does not depend on its heading text. The heading is a label; the identifier is the address. Renaming a heading does not break references.
- **Self-containment.** Every element is readable in isolation. An element does not rely on "as stated above" or on an ambiguous pronoun; it uses a reference instead. This is what makes element-based reading safe.
- **Retrieval-oriented annotation.** An annotation states the element's scope and may state what the element does not cover. It does not retell the content.
- **Single source of truth.** Annotations, definitions, and references live with the elements they describe. Any index is derived, never authoritative.
- **Document-level versioning.** The document is the versioning unit. Elements are not versioned separately; a changelog entry names the affected element identifiers.
- **Advisory structural verification.** Missing annotations, dangling references, duplicate identifiers, depth violations, and terms without entries are detected structurally. Findings are advisory and never block an edit.

## 6. Reading and editing model

**Reading** follows progressive disclosure: the agent reads the annotation tree, opens only the branches it needs, and fetches a single element when the annotation is not enough. The cost of a typical read is proportional to the elements used, not to the file size.

**Editing** targets an element. The assistant preserves reference integrity: a changed heading label does not change the element's identity, and inbound references remain valid. A change report lists the affected elements by identifier and annotation, not by line range.

**Review** is element-based: the reviewer sees which elements changed and what each element is for. This keeps review meaningful even when the diff is large.

## 7. Language and style

The governed corpus is English-only. The style contract is part of the model, not a matter of taste:

- one canonical term per concept;
- short sentences and short paragraphs;
- explicit modality;
- no idioms, metaphors, or marketing language;
- no deictic references ("above", "below", "the previous section") in place of links;
- no pronouns with an unclear referent.

Operator-facing communication remains Russian. It is conversation, not documentation, and is not stored in the corpus.

## 8. Glossary model

The glossary is the controlled vocabulary of the project and the single source of term definitions.

- Each term is an addressable element with a stable identifier.
- A term entry carries its canonical form, definition, and status (canonical, synonym, deprecated).
- A term entry links to the element that elaborates the term in context.
- The first mention of a term in a document links to the term entry.
- Deprecated terms are recorded but not used in new text.
- In an English-only corpus, Russian equivalents are not part of the corpus; they may appear only in operator conversation.

## 9. Authority and lifecycle

- Every document has an identifier, a version, a status (active, draft, archive), and a changelog.
- The document is the versioning unit; element changes roll up into the document version.
- The changelog names the affected element identifiers.
- The documentation corpus is authoritative; there is no parallel translated corpus.
- Archived documents are history, never current authority.

## 10. What the assistant does

At the level of principles, the assistant:

- builds and refreshes the element tree from the documentation;
- exposes the annotation tree for cheap navigation;
- fetches a single element on request;
- edits a single element while preserving reference integrity;
- detects structural defects (missing annotation, dangling reference, duplicate identifier, depth violation, term without an entry);
- reports changes at element granularity.

Storage format, parsing, indexing, user interface, and algorithms are explicitly out of scope for this concept.

## 11. Effectiveness criteria

The model is effective when:

- a typical question is answered by reading annotations or one element, not a whole document;
- the token cost of a typical read is lower than file-based reading;
- edits leave no dangling references;
- every non-paragraph element has an annotation;
- review effort is bounded by the changed elements, not by the file size.

## 12. Relationship to the current model

This concept replaces the current Spec + Guide model for the project's documentation:

- the corpus is English-only; Russian guides are retired;
- the line is not the primary unit; structural limits replace line limits;
- heading anchors are not reference addresses; stable element identifiers are;
- the manifest becomes a derived index of elements, not the primary navigation surface.

The framework corpus under `.council/` is the framework's own documentation and remains governed by its own rules until a separate migration decision. The migration of existing project documents is a separate session. This document defines the target, not the migration mechanics.

## 13. Non-goals

- implementation of storage, parsing, tooling, user interface, or algorithms;
- human-oriented guides and translations;
- per-element versioning;
- new approval gates or new state files. The project's approval and commit-audit principles remain in force.

## 14. Risks and trade-offs

- **Annotation drift.** A stale annotation misleads more than no annotation. Mitigation: annotations are short, structural audit flags missing or obviously stale ones, and a stale annotation is a defect.
- **Identity overhead.** Identifiers must be maintained. Mitigation: only structural elements carry identifiers; paragraphs and leaf blocks do not.
- **Depth cap.** Two levels force document splits. Mitigation: split along coherent topic boundaries; a split is cheaper than an unpredictable tree.
- **Machine-first prose.** It can be harder for humans. Mitigation: annotations double as summaries, and operator communication stays in Russian.
- **Link maintenance.** Stable identifiers reduce breakage but do not eliminate it. Mitigation: dangling references are audited.

## 15. Deferred decisions

The following are implementation decisions for a separate session:

- the carrier and exact syntax of annotations;
- the format and scope of element identifiers;
- the format and derivation of the element index;
- tooling and workflow integration;
- the migration plan for existing documents.
