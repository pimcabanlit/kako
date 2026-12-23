"""The three-way test on local Meko, the way it is recorded: every made-up lesson in one shared
datapack, and in each case the family finds the ones that still count there and no other."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from kako.evals.commands import _family
from kako.evals.lesson_test import Case, KeptFinds, LessonTestError, read_cases
from tests.conftest import MakeSettings
from tests.integration.test_meko_adapter import throwaway_datapack

pytestmark = pytest.mark.integration
SHARED, BILLS = read_cases()


async def test_each_family_finds_what_still_counts_at_its_place(
    test_meko_url: str, make_settings: MakeSettings, tmp_path: Path
) -> None:
    finds = KeptFinds(tmp_path / "found.json")
    async with throwaway_datapack(test_meko_url) as datapack_id:
        settings = make_settings(
            model_mode="record", meko_mcp_url=test_meko_url, meko_shared_datapack_id=datapack_id
        )
        async with _family(settings, None, SHARED, finds) as family:

            async def look(case: Case) -> None:
                found = await family(case.id)(case.place, case.bill)
                expected = {s.doc.lesson.ref for s in case.opens}
                assert {f.lesson.ref for f in found} == expected, case.id
                # A replay hands back word for word what Meko said.
                assert await finds.replaying(case.id)(case.place, case.bill) == found

            await asyncio.gather(*(look(case) for case in BILLS))


async def test_made_up_lessons_never_go_to_meko_cloud(
    make_settings: MakeSettings, tmp_path: Path
) -> None:
    settings = make_settings(
        model_mode="record", meko_mcp_url="https://mcp.mekodata.ai/mcp",
        meko_shared_datapack_id="shared",
    )  # fmt: skip
    with pytest.raises(LessonTestError, match="on local Meko only"):
        async with _family(settings, None, SHARED, KeptFinds(tmp_path / "found.json")):
            pass
