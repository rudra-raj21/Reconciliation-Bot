from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import Numeric, Text
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator


class ExactDecimal(TypeDecorator[Decimal]):
    """SQLAlchemy TypeDecorator storing exact Decimal values without float conversion.

    - On SQLite (and dialects without native exact decimal storage): stores as TEXT
      preserving full precision.
    - On PostgreSQL: stores as NUMERIC(precision, scale).
    """

    impl = Text
    cache_ok = True

    def __init__(self, precision: int = 18, scale: int = 4) -> None:
        super().__init__()
        self.precision = precision
        self.scale = scale

    def load_dialect_impl(self, dialect: Dialect) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(Numeric(self.precision, self.scale))
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value: Decimal | int | str | None, dialect: Dialect) -> Any:
        if value is None:
            return None
        if isinstance(value, float):
            raise TypeError(
                "Float passed to ExactDecimal; convert explicitly via Decimal(str(x)) to prevent precision loss."
            )
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
        if dialect.name == "postgresql":
            return dec
        # Normalize without scientific notation so SQLite TEXT is human- and audit-readable
        quant = Decimal(10) ** -self.scale
        return format(dec.quantize(quant), "f")

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        if value is None:
            return None
        if isinstance(value, Decimal):
            return value
        try:
            return Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError(f"Invalid stored ExactDecimal value: {value!r}") from exc
