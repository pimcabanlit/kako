"""The worked example's household (docs/data-model.md, "Worked example: a new job") as fact rows in
memory, built from the demo files (`data/demo-household/`) by `kako.demo.memory`, so the engine
tests and the demo data can't drift apart. `build` does the same for any household in files, such as
the family with a mother abroad (`FAMILY_DIR`), its real months included.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from kako.demo.files import DemoHousehold, read_demo
from kako.demo.memory import InMemory as Villanueva
from kako.demo.memory import in_memory
from tests.support.facts import HOUSEHOLD

SEP_15 = date(2026, 9, 15)  # plan v2
DEC_1 = date(2026, 12, 1)  # plan v3


def build(
    through: datetime | None = datetime(2027, 1, 1, tzinfo=UTC), demo: DemoHousehold | None = None
) -> Villanueva:
    return in_memory(demo or read_demo(), through, household_id=HOUSEHOLD)


__all__ = ["DEC_1", "SEP_15", "Villanueva", "build"]
