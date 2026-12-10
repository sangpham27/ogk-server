"""SC-021: the largest document compiles and signs in at most 1 s p95 (task T340; FR-106).

20 trials of compile (canonical JSON) plus Ed25519 signature of the maximum document built by
tests/unit/policies/test_document_size.py. Wall clock; the values go to the
``policy_compile_time`` report. T349 repeats the measurement on the 1 GiB VPS.
"""

from __future__ import annotations

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from ogk.modules.policies.domain.effective import EffectivePolicyCompiler
from ogk.platform.security.signing import PolicySigner
from tests.perf.harness import Measurement, stopwatch
from tests.unit.policies.test_document_size import MIB, maximum_inputs

pytestmark = [pytest.mark.perf, pytest.mark.req("SC-021", "FR-106")]

TRIALS = 20
LIMIT_SEC = 1.0


def test_the_maximum_document_compiles_and_signs_within_1_s_p95() -> None:
    inputs = maximum_inputs()
    pem = Ed25519PrivateKey.generate().private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    )
    signer = PolicySigner(pem.decode(), key_id="perf")
    compiler = EffectivePolicyCompiler()
    measurement = Measurement(
        "policy_compile_time",
        unit="s",
        clock="wall",
        limit=LIMIT_SEC,
        description="compile + sign of the maximum policy document (SC-021)",
    )
    for _ in range(TRIALS):
        with stopwatch() as elapsed:
            data = compiler.canonical(inputs)
            signer.sign(data)
        measurement.record(elapsed(), bytes=len(data))
    measurement.write()
    summary = measurement.summary()
    assert data
    assert len(data) <= MIB
    assert summary["n"] == TRIALS
    assert summary["p95"] <= LIMIT_SEC, summary
