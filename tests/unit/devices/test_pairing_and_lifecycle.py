"""Pairing codes and the device lifecycle in the domain (tasks T081; FR-016 - FR-018, FR-021).

A pairing code is 8 Crockford Base32 characters (no I, L, O, U), shown as ``XXXX-XXXX`` and
accepted in any letter case, with or without the dash. It is valid for 10 minutes from issue and
can be used once. A device goes ``ACTIVE -> REVOKED -> REMOVED`` and never back.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import random
import uuid

import pytest
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.domain.pairing import (
    ALPHABET,
    CODE_LIFETIME,
    EnrollmentCode,
    PairingCode,
    PairingCodeInvalid,
)

from ogk.shared.domain.errors import Conflict, NotFound

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-016", "FR-017", "FR-018", "FR-021")]
NOW = dt.datetime(2026, 12, 5, 8, 0, tzinfo=dt.UTC)


# --------------------------------------------------------------------- the code itself
def test_the_alphabet_is_crockford_base32() -> None:
    assert ALPHABET == "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    assert len(set(ALPHABET)) == 32
    assert not set("ILOU") & set(ALPHABET)


def test_a_generated_code_has_eight_characters_from_the_alphabet() -> None:
    codes = {PairingCode.generate() for _ in range(200)}
    assert len(codes) == 200  # unpredictable: no repeats in a small sample
    for code in codes:
        assert len(code.value) == 8
        assert set(code.value) <= set(ALPHABET)


def test_generation_uses_the_secrets_module() -> None:
    """A seeded ``random`` must have no influence: codes come from ``secrets`` (data-model §3.3)."""
    random.seed(1)
    first = PairingCode.generate()
    random.seed(1)
    assert PairingCode.generate() != first


def test_a_code_is_shown_as_two_groups_of_four() -> None:
    assert PairingCode("ABCD2345").display == "ABCD-2345"


@pytest.mark.parametrize(
    "typed", ["ABCD-2345", "abcd-2345", "ABCD2345", "abcd2345", "  aBcD-2345 ", "AbCd2345"]
)
def test_case_and_the_dash_do_not_matter(typed: str) -> None:
    assert PairingCode.parse(typed) == PairingCode("ABCD2345")


@pytest.mark.parametrize(
    "typed",
    [
        "",
        "ABCD-234",  # 7 characters
        "ABCD-23456",  # 9 characters
        "ABCD-23I5",  # I is not in the alphabet
        "ABCD-23L5",
        "ABCD-23O5",
        "ABCD-23U5",
        "AB-CD-2345",  # a dash elsewhere
        "ABCD_2345",
        "ABCD--2345",
        "ABCD 2345",
        "ÄBCD-2345",
    ],
    ids=[
        "empty",
        "seven",
        "nine",
        "letter-I",
        "letter-L",
        "letter-O",
        "letter-U",
        "dash-misplaced",
        "underscore",
        "two-dashes",
        "inner-space",
        "non-ascii",
    ],
)
def test_anything_else_is_not_a_code(typed: str) -> None:
    with pytest.raises(PairingCodeInvalid):
        PairingCode.parse(typed)


def test_an_invalid_code_reports_the_uniform_error_without_the_input() -> None:
    with pytest.raises(PairingCodeInvalid) as caught:
        PairingCode.parse("ZZZZ-ZZZI")
    assert caught.value.code == "PAIRING_CODE_INVALID"
    assert "ZZZZ" not in str(caught.value) + caught.value.message


def test_a_code_never_appears_in_its_repr() -> None:
    assert "ABCD2345" not in repr(PairingCode("ABCD2345"))


# --------------------------------------------------------------------- the issued code
def issued(**overrides: object) -> EnrollmentCode:
    code = EnrollmentCode.issue(
        code_id=uuid.uuid4(),
        parent_id=uuid.uuid4(),
        child_id=uuid.uuid4(),
        code_hash=bytes(32),
        consent_text_version="v1",
        now=NOW,
    )
    return dataclasses.replace(code, **overrides)  # type: ignore[arg-type]


def test_an_issued_code_records_consent_at_the_request_time() -> None:
    code = issued()
    assert code.consent_at == code.created_at == NOW
    assert code.consent_text_version == "v1"
    assert code.expires_at == NOW + CODE_LIFETIME == NOW + dt.timedelta(minutes=10)
    assert code.consumed_at is None
    assert code.consumed_device_id is None
    assert code.revoked_at is None


def test_a_code_is_valid_until_ten_minutes_after_issue() -> None:
    code = issued()
    assert code.is_usable(NOW)
    assert code.is_usable(NOW + CODE_LIFETIME - dt.timedelta(microseconds=1))
    assert not code.is_usable(NOW + CODE_LIFETIME)  # the expiry instant is the first invalid one
    assert not code.is_usable(NOW + CODE_LIFETIME + dt.timedelta(seconds=1))


def test_a_code_is_used_once() -> None:
    device_id = uuid.uuid4()
    used = issued().consume(NOW + dt.timedelta(minutes=1), device_id)
    assert used.consumed_at == NOW + dt.timedelta(minutes=1)
    assert used.consumed_device_id == device_id
    assert not used.is_usable(NOW + dt.timedelta(minutes=2))
    with pytest.raises(PairingCodeInvalid):
        used.consume(NOW + dt.timedelta(minutes=2), uuid.uuid4())


@pytest.mark.parametrize(
    "overrides",
    [{"revoked_at": NOW}, {"consumed_at": NOW, "consumed_device_id": uuid.uuid4()}],
    ids=["revoked", "used"],
)
def test_a_revoked_or_used_code_cannot_be_consumed(overrides: dict[str, object]) -> None:
    code = issued(**overrides)
    assert not code.is_usable(NOW)
    with pytest.raises(PairingCodeInvalid):
        code.consume(NOW, uuid.uuid4())


def test_an_expired_code_cannot_be_consumed() -> None:
    with pytest.raises(PairingCodeInvalid):
        issued().consume(NOW + CODE_LIFETIME, uuid.uuid4())


def test_a_code_that_was_never_requested_with_consent_is_impossible() -> None:
    with pytest.raises(ValueError, match="consent"):
        EnrollmentCode.issue(
            code_id=uuid.uuid4(),
            parent_id=uuid.uuid4(),
            child_id=uuid.uuid4(),
            code_hash=bytes(32),
            consent_text_version="",
            now=NOW,
        )


# --------------------------------------------------------------------- the device lifecycle
def test_an_active_device_is_revoked_then_removed() -> None:
    revoked = DeviceStatus.ACTIVE.revoke()
    assert revoked is DeviceStatus.REVOKED
    assert revoked.remove() is DeviceStatus.REMOVED


def test_an_active_device_can_be_removed_directly() -> None:
    assert DeviceStatus.ACTIVE.remove() is DeviceStatus.REMOVED


@pytest.mark.parametrize(
    "status", [DeviceStatus.REVOKED, DeviceStatus.REMOVED, DeviceStatus.DELETION_PENDING]
)
def test_only_an_active_device_can_be_revoked(status: DeviceStatus) -> None:
    with pytest.raises(Conflict):
        status.revoke()


def test_a_removed_device_is_gone() -> None:
    with pytest.raises(NotFound):
        DeviceStatus.REMOVED.remove()


def test_a_device_being_deleted_with_its_child_cannot_be_removed() -> None:
    with pytest.raises(Conflict):
        DeviceStatus.DELETION_PENDING.remove()


def test_a_device_is_never_reactivated() -> None:
    """No transition leads back to ACTIVE; re-enrollment creates a new device (US2.20)."""
    assert not any(hasattr(status, "reactivate") for status in DeviceStatus)
    assert DeviceStatus.ACTIVE.accepts_credentials
    for status in (DeviceStatus.REVOKED, DeviceStatus.REMOVED, DeviceStatus.DELETION_PENDING):
        assert not status.accepts_credentials
