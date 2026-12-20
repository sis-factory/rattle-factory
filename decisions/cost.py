"""What a ticket may cost. Pure: one limit for everything ever spent on a ticket."""

from collections.abc import Set
from decimal import Decimal

from contracts.models import Level, WorkRules


def limit_for(rules: WorkRules, levels: Set[Level]) -> Decimal:
    """Once the high model is involved its limit holds, for cheap and high calls together."""
    return rules.max_cost_high if Level.HIGH in levels else rules.max_cost_cheap
