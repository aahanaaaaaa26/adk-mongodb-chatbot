"""MongoDB integration package."""

from db.client import MongoDatabaseManager, serialize_mongo_doc
from db.repository import (
    AmbiguousRecordError,
    ConcurrencyError,
    DatabaseOperationError,
    DuplicateRecordError,
    InvalidStateTransitionError,
    ReadOnlyModeError,
    RecordNotFoundError,
    StoreRepository,
)

__all__ = [
    "MongoDatabaseManager",
    "StoreRepository",
    "serialize_mongo_doc",
    "AmbiguousRecordError",
    "ConcurrencyError",
    "DatabaseOperationError",
    "DuplicateRecordError",
    "InvalidStateTransitionError",
    "ReadOnlyModeError",
    "RecordNotFoundError",
]
