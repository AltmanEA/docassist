"""docassist — reading path of the documentation assistant (slice S1).

Public API:

- :func:`parse_document` — strict parse of one document into the
  ``document -> L1 -> L2`` tree with findings;
- :func:`outline` — resolve a document ID within a corpus root and return the
  read envelope;
- :func:`is_valid_id` — D1-A identifier format check.
"""

from .metadata import is_valid_id
from .read import outline
from .tree import Element, Finding, ParseResult, parse_document

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "Element",
    "Finding",
    "ParseResult",
    "is_valid_id",
    "outline",
    "parse_document",
]