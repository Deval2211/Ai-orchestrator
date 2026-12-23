from datetime import datetime, timedelta, timezone

from ai_orchestrator.config.schema import FailurePolicyConfig
from ai_orchestrator.registry.cooldown import cooldown_active, failure_outcome


def test_retry_after_precedence():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    status, until = failure_outcome(
        "inst-a",
        "rate_limited",
        {"retry_after": 30},
        consecutive_failures=0,
        policy=FailurePolicyConfig(),
        now=now,
    )
    assert status == "cooldown"
    assert until == "2026-01-01T00:00:30.000+00:00"


def test_exponential_backoff_steps():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    policy = FailurePolicyConfig(cooldown_seconds=(60.0, 300.0, 1800.0), jitter_max=0.0)
    s1, u1 = failure_outcome("inst-a", "rate_limited", {}, 0, policy, now=now)
    s2, u2 = failure_outcome("inst-a", "rate_limited", {}, 1, policy, now=now)
    s3, u3 = failure_outcome("inst-a", "rate_limited", {}, 5, policy, now=now)
    assert (s1, u1) == ("cooldown", "2026-01-01T00:01:00.000+00:00")
    assert (s2, u2) == ("cooldown", "2026-01-01T00:05:00.000+00:00")
    assert (s3, u3) == ("cooldown", "2026-01-01T00:30:00.000+00:00")


def test_quota_disables_account():
    status, until = failure_outcome(
        "inst-a", "quota_exhausted", {"reset_at": "2026-02-01T00:00:00Z"}, 0, FailurePolicyConfig()
    )
    assert status == "disabled"
    assert until == "2026-02-01T00:00:00Z"


def test_expired_cooldown_is_not_active():
    future = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
    past = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    assert cooldown_active(future) is True
    assert cooldown_active(past) is False
