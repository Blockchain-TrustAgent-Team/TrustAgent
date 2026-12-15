from enum import StrEnum


class OrderStatus(StrEnum):
    ESCROWED = "ESCROWED"
    REVIEWING = "REVIEWING"
    REVISING = "REVISING"
    SETTLED = "SETTLED"
    REFUNDED = "REFUNDED"


class TransactionStatus(StrEnum):
    PENDING = "PENDING"
    UNKNOWN = "UNKNOWN"
    VALID = "VALID"
    INVALID = "INVALID"
