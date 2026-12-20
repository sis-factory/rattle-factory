"""What a customer wants to buy."""

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class Line:
    product: str
    price: Decimal
    count: int = 1

    @property
    def total(self) -> Decimal:
        return self.price * self.count


@dataclass
class Basket:
    customer: str
    lines: list[Line] = field(default_factory=list)

    def add(self, product: str, price: Decimal, count: int = 1) -> None:
        if count < 1 or price < 0:
            raise ValueError("count must be at least 1, and price can't be negative")
        self.lines.append(Line(product, price, count))

    @property
    def total(self) -> Decimal:
        return sum((line.total for line in self.lines), Decimal())
