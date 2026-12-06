"""The Device aggregate, fingerprints, and device credentials (tasks T089; FR-019 - FR-021, R-10).

Enrollment copies the parent's consent from the pairing code to the device and records the
enrollment time separately. Credentials are opaque tokens kept only as hashes: access tokens live
15 minutes, refresh tokens 90 days.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from ogk.modules.devices.domain.credentials import (
    ACCESS_TTL,
    REFRESH_TTL,
    CredentialKind,
    DeviceCredential,
)
from ogk.modules.devices.domain.device import Device
from ogk.modules.devices.domain.fingerprint import Fingerprint
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.domain.pairing import EnrollmentCode
from ogk.shared.domain.errors import Conflict, InvalidValue, NotFound

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-019", "FR-020", "FR-021")]
ISSUED = dt.datetime(2026, 12, 5, 8, 0, tzinfo=dt.UTC)
NOW = ISSUED + dt.timedelta(minutes=4)


def code() -> EnrollmentCode:
    return EnrollmentCode.issue(
        code_id=uuid.uuid4(),
        parent_id=uuid.uuid4(),
        child_id=uuid.uuid4(),
        code_hash=bytes(32),
        consent_text_version="v1.2",
        now=ISSUED,
    )


def enrolled(pairing: EnrollmentCode | None = None) -> Device:
    return Device.enroll(
        device_id=uuid.uuid4(),
        code=pairing or code(),
        fingerprint_hmac=b"f" * 32,
        name="Study PC",
        agent_version="1.0.0",
        os_version="Windows 11 23H2",
        now=NOW,
    )


# --------------------------------------------------------------------- fingerprint
@pytest.mark.parametrize("length", [16, 64, 128])
def test_a_fingerprint_has_16_to_128_characters(length: int) -> None:
    assert Fingerprint("a" * length).value == "a" * length


@pytest.mark.parametrize(
    "value", ["", "a" * 15, "a" * 129, " " * 20], ids=["empty", "15", "129", "blank"]
)
def test_anything_else_is_not_a_fingerprint(value: str) -> None:
    with pytest.raises(InvalidValue):
        Fingerprint(value)


def test_a_fingerprint_never_appears_in_its_repr() -> None:
    assert "secret-fingerprint" not in repr(Fingerprint("secret-fingerprint-0001"))


# --------------------------------------------------------------------- device
def test_enrollment_copies_the_consent_and_records_its_own_time() -> None:
    pairing = code()
    device = enrolled(pairing)
    assert device.parent_id == pairing.parent_id
    assert device.child_id == pairing.child_id
    assert device.consent_by_user_id == pairing.parent_id
    assert device.consent_at == pairing.consent_at == ISSUED
    assert device.consent_text_version == "v1.2"
    assert device.enrolled_at == NOW != device.consent_at
    assert device.status is DeviceStatus.ACTIVE
    assert (device.revoked_at, device.removed_at) == (None, None)
    assert (device.command_seq, device.version) == (0, 1)


@pytest.mark.parametrize("name", ["", "x" * 65, "   "], ids=["empty", "65", "blank"])
def test_a_device_name_has_1_to_64_characters(name: str) -> None:
    with pytest.raises(InvalidValue):
        Device.enroll(
            device_id=uuid.uuid4(),
            code=code(),
            fingerprint_hmac=b"f" * 32,
            name=name,
            agent_version="1.0.0",
            os_version="Windows 11",
            now=NOW,
        )


def test_a_device_name_is_trimmed() -> None:
    device = Device.enroll(
        device_id=uuid.uuid4(),
        code=code(),
        fingerprint_hmac=b"f" * 32,
        name="  Study PC ",
        agent_version="1.0.0",
        os_version="Windows 11",
        now=NOW,
    )
    assert device.name == "Study PC"


def test_revoking_then_removing_records_both_times() -> None:
    later = NOW + dt.timedelta(hours=1)
    revoked = enrolled().revoke(later)
    assert (revoked.status, revoked.revoked_at, revoked.version) == (DeviceStatus.REVOKED, later, 2)
    removed = revoked.remove(later + dt.timedelta(hours=1))
    assert removed.status is DeviceStatus.REMOVED
    assert removed.revoked_at == later
    assert removed.removed_at == later + dt.timedelta(hours=1)
    assert removed.version == 3


def test_lifecycle_guards_apply_to_the_device() -> None:
    revoked = enrolled().revoke(NOW)
    with pytest.raises(Conflict):
        revoked.revoke(NOW)
    with pytest.raises(NotFound):
        revoked.remove(NOW).remove(NOW)


# --------------------------------------------------------------------- credentials
def test_access_and_refresh_lifetimes() -> None:
    assert dt.timedelta(minutes=15) == ACCESS_TTL
    assert dt.timedelta(days=90) == REFRESH_TTL


@pytest.mark.parametrize(
    ("kind", "ttl"), [(CredentialKind.ACCESS, ACCESS_TTL), (CredentialKind.REFRESH, REFRESH_TTL)]
)
def test_a_credential_expires_after_its_lifetime(kind: CredentialKind, ttl: dt.timedelta) -> None:
    family = uuid.uuid4()
    credential = DeviceCredential.issue(
        credential_id=uuid.uuid4(),
        device_id=uuid.uuid4(),
        kind=kind,
        token_hash=b"t" * 32,
        family_id=family,
        now=NOW,
    )
    assert credential.expires_at == NOW + ttl
    assert credential.family_id == family
    assert credential.is_current(NOW)
    assert credential.is_current(NOW + ttl - dt.timedelta(microseconds=1))
    assert not credential.is_current(NOW + ttl)
    assert (credential.used_at, credential.rotation_key, credential.replaced_by_id) == (None,) * 3


def test_a_revoked_credential_is_not_current() -> None:
    credential = DeviceCredential.issue(
        credential_id=uuid.uuid4(),
        device_id=uuid.uuid4(),
        kind=CredentialKind.ACCESS,
        token_hash=b"t" * 32,
        family_id=uuid.uuid4(),
        now=NOW,
    )
    assert not credential.revoke(NOW).is_current(NOW)


def test_a_credential_hash_never_appears_in_its_repr() -> None:
    credential = DeviceCredential.issue(
        credential_id=uuid.uuid4(),
        device_id=uuid.uuid4(),
        kind=CredentialKind.REFRESH,
        token_hash=b"\x01" * 32,
        family_id=uuid.uuid4(),
        now=NOW,
    )
    assert repr(b"\x01" * 32) not in repr(credential)
