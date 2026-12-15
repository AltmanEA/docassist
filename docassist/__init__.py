"""docassist — reading path of the documentation assistant (slice S1).

Public API:

- :func:`parse_document` — strict parse of one document into the
  ``document -> L1 -> L2`` tree with findings;
- :func:`outline` — resolve a document ID within a corpus root and return the
  read envelope;
- :func:`list_documents` — list every governed document under a corpus root,
  sorted by relative posix path;
- :func:`open_element` — open one structural element (document/L1/L2) by exact
  ID;
- :func:`resolve` — resolve an identifier (live ID or ``@replaces`` alias
  chain) to identity;
- :func:`reindex` — rebuild the index cache of a corpus root atomically
  (the only write operation; slice S2);
- :func:`prepare` — validate an element-intent against a corpus root and
  return the read-only change report + intent digest (slice S3a; writes
  NOTHING anywhere);
- :func:`apply` — apply a digest-verified element-intent as ONE atomic write
  to the target document plus its changelog record (slice S3b);
- :func:`move_document` — move one document between two corpora, byte- and ID-
  preserving, with one changelog record on each side (slice S4b; never commits);
- :func:`is_valid_id` — D1-A identifier format check.
"""

from .metadata import is_valid_id
from .move import move_document
from .read import list_documents, open_element, outline, reindex, resolve
from .tree import Element, Finding, ParseResult, parse_document
from .write import apply, prepare

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "Element",
    "Finding",
    "ParseResult",
    "apply",
    "is_valid_id",
    "list_documents",
    "move_document",
    "open_element",
    "outline",
    "parse_document",
    "prepare",
    "reindex",
    "resolve",
]
