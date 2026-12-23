"""What a figure, or a month of the path, read: its facts, a what-if's overrides, other figures.

Every read of the household goes through a trace, so what a number rests on is recorded by the
reading itself and never listed by hand.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from kako.engine.figures import Figure, FigureRef, FigureValue
from kako.engine.inputs import EngineInputError, Inputs, Value
from kako.facts.model import FactValue


class Trace:
    """What one figure read: facts, overrides and other figures."""

    def __init__(self, inputs: Inputs) -> None:
        self.inputs = inputs
        self.facts: set[uuid.UUID] = set()
        self.overrides: set[uuid.UUID] = set()
        self.figures: set[FigureRef] = set()

    def _read(self, entity_id: uuid.UUID | None, attribute: str) -> FactValue | None:
        found: Value | None = self.inputs.get(entity_id, attribute)
        if found is None:
            return None
        if found.fact_id is not None:
            self.facts.add(found.fact_id)
        if found.override_id is not None:
            self.overrides.add(found.override_id)
        return found.value

    def money(self, entity_id: uuid.UUID | None, attribute: str) -> int | None:
        value = self._read(entity_id, attribute)
        if value is None or (isinstance(value, int) and not isinstance(value, bool)):
            return value
        raise EngineInputError(f"{attribute} isn't a whole number")

    count = money  # whole numbers that aren't money (months, a day, a priority)

    def rate(self, entity_id: uuid.UUID | None, attribute: str) -> Decimal | None:
        value = self._read(entity_id, attribute)
        if value is None or isinstance(value, Decimal):
            return value
        raise EngineInputError(f"{attribute} isn't a rate")

    def text(self, entity_id: uuid.UUID | None, attribute: str) -> str | None:
        value = self._read(entity_id, attribute)
        if value is None or isinstance(value, str):
            return value
        raise EngineInputError(f"{attribute} isn't text")

    def day(self, entity_id: uuid.UUID | None, attribute: str) -> date | None:
        value = self._read(entity_id, attribute)
        if value is None or isinstance(value, date):
            return value
        raise EngineInputError(f"{attribute} isn't a date")

    def allocation(self, entity_id: uuid.UUID) -> int:
        """`plan.allocation`, optional: none is ₱0 a month."""
        return self.money(entity_id, "plan.allocation") or 0

    def use(self, figure: Figure) -> FigureValue | None:
        self.figures.add(figure.ref)
        return figure.value
