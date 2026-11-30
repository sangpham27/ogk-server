"""Child entity: data minimization, age band, time zone (tasks T061; FR-012, FR-013)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid

import pytest

from ogk.modules.households.domain.child import AgeBand, Child, ChildChanges
from ogk.shared.domain.errors import InvalidValue
from ogk.shared.domain.value_objects import TimeZone

pytestmark = pytest.mark.unit
NOW = dt.datetime(2026, 11, 29, 8, 0, tzinfo=dt.UTC)


def new_child(**overrides: object) -> Child:
    values: dict[str, object] = {
        "child_id": uuid.uuid4(),
        "parent_id": uuid.uuid4(),
        "display_name": "Kid",
        "age_band": "AGE_6_11",
        "time_zone": "Europe/Berlin",
        "now": NOW,
    }
    values.update(overrides)
    return Child.create(**values)  # type: ignore[arg-type]


@pytest.mark.req("FR-013")
def test_a_child_holds_only_the_minimal_profile() -> None:
    fields = {f.name for f in dataclasses.fields(Child)}
    assert fields == {
        "id",
        "parent_id",
        "display_name",
        "age_band",
        "time_zone",
        "version",
        "created_at",
        "updated_at",
    }


@pytest.mark.req("FR-012")
def test_a_new_child_belongs_to_exactly_one_parent() -> None:
    parent = uuid.uuid4()
    child = new_child(parent_id=parent)
    assert child.parent_id == parent
    assert child.version == 1
    assert child.created_at == child.updated_at == NOW
    assert child.time_zone == TimeZone("Europe/Berlin")
    assert child.age_band is AgeBand.AGE_6_11


def test_the_age_bands_are_the_four_documented_ranges() -> None:
    assert [band.value for band in AgeBand] == ["UNDER_6", "AGE_6_11", "AGE_12_14", "AGE_15_17"]


@pytest.mark.parametrize(
    ("field", "value", "issue"),
    [
        ("display_name", "", "DISPLAY_NAME_REQUIRED"),
        ("display_name", "   ", "DISPLAY_NAME_REQUIRED"),
        ("display_name", "x" * 65, "DISPLAY_NAME_TOO_LONG"),
        ("age_band", "AGE_18_PLUS", "UNKNOWN_AGE_BAND"),
        ("time_zone", "Mars/Olympus", "UNKNOWN_TIME_ZONE"),
    ],
)
def test_invalid_profile_values_are_rejected(field: str, value: str, issue: str) -> None:
    with pytest.raises(InvalidValue) as exc:
        new_child(**{field: value})
    assert exc.value.details == [{"field": field, "issue": issue}]


def test_display_names_are_trimmed_and_nicknames_are_allowed() -> None:
    assert new_child(display_name="  Bug  ").display_name == "Bug"
    assert new_child(display_name="x" * 64).display_name == "x" * 64


@pytest.mark.req("FR-012")
def test_updates_bump_the_version_only_when_something_changes() -> None:
    child = new_child()
    later = NOW + dt.timedelta(minutes=5)
    assert child.apply(ChildChanges(), later) is False
    assert child.version == 1
    assert child.apply(ChildChanges(display_name="Bee", time_zone="Asia/Tokyo"), later) is True
    assert (child.display_name, child.time_zone.name, child.version) == ("Bee", "Asia/Tokyo", 2)
    assert child.updated_at == later
    assert child.apply(ChildChanges(display_name="Bee"), later) is False
    assert child.version == 2


def test_updates_are_validated() -> None:
    with pytest.raises(InvalidValue):
        new_child().apply(ChildChanges(age_band="ADULT"), NOW)
