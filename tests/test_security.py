"""Authentication tests."""

import importlib
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def security(monkeypatch, request):
    """Reload the security module with a chosen environment."""

    def _build(**env):
        for key in ("MANAGER_PASSWORD", "MANAGER_PASSWORD_HASH", "ENVIRONMENT"):
            monkeypatch.delenv(key, raising=False)
        for key, value in env.items():
            monkeypatch.setenv(key, value)

        import config as config_module

        importlib.reload(config_module)
        import utils.security as security_module

        return importlib.reload(security_module)

    yield _build

    # Leave the modules in a clean state for other test files.
    import config as config_module

    importlib.reload(config_module)
    import utils.security as security_module

    importlib.reload(security_module)


class TestHashing:
    def test_round_trip(self, security):
        sec = security(ENVIRONMENT="test")
        stored = sec.hash_password("s3cret-pass")
        assert sec.check_password("s3cret-pass", stored)

    def test_wrong_password_rejected(self, security):
        sec = security(ENVIRONMENT="test")
        stored = sec.hash_password("s3cret-pass")
        assert not sec.check_password("wrong", stored)

    def test_salt_is_random_per_hash(self, security):
        """A shared static salt made one precomputed hash work everywhere."""
        sec = security(ENVIRONMENT="test")
        assert sec.hash_password("same") != sec.hash_password("same")

    def test_hash_records_its_parameters(self, security):
        sec = security(ENVIRONMENT="test")
        algorithm, iterations, _, _ = sec.hash_password("x").split("$")
        assert algorithm == "pbkdf2_sha256"
        assert int(iterations) >= 200_000

    def test_plaintext_never_appears_in_the_hash(self, security):
        sec = security(ENVIRONMENT="test")
        assert "hunter2" not in sec.hash_password("hunter2")

    def test_malformed_stored_hash_is_rejected(self, security):
        sec = security(ENVIRONMENT="test")
        for bad in ("", "garbage", "a$b$c", "md5$1$x$y"):
            assert not sec.check_password("x", bad)

    def test_empty_password_is_rejected(self, security):
        sec = security(ENVIRONMENT="test")
        stored = sec.hash_password("real")
        assert not sec.check_password("", stored)


class TestVerifyPassword:
    def test_uses_configured_plain_password(self, security):
        sec = security(MANAGER_PASSWORD="everest2026", ENVIRONMENT="test")
        assert sec.verify_password("everest2026")
        assert not sec.verify_password("1234")

    def test_uses_configured_hash(self, security):
        sec = security(ENVIRONMENT="test")
        stored = sec.hash_password("from-hash")
        sec = security(MANAGER_PASSWORD_HASH=stored, ENVIRONMENT="test")
        assert sec.verify_password("from-hash")
        assert not sec.verify_password("nope")

    def test_hash_takes_precedence_over_plain(self, security):
        sec = security(ENVIRONMENT="test")
        stored = sec.hash_password("winner")
        sec = security(
            MANAGER_PASSWORD_HASH=stored,
            MANAGER_PASSWORD="loser",
            ENVIRONMENT="test",
        )
        assert sec.verify_password("winner")
        assert not sec.verify_password("loser")

    def test_production_without_a_password_fails_closed(self, security):
        """v2 fell back to '1234' -- and printed it in the Help tab."""
        sec = security(ENVIRONMENT="production")
        assert not sec.verify_password("1234")
        assert not sec.verify_password("")
        assert not sec.verify_password("anything")

    def test_development_fallback_still_works(self, security):
        sec = security(ENVIRONMENT="development")
        assert sec.verify_password("1234")
        assert sec.is_using_fallback_password()

    def test_configured_password_clears_the_fallback_flag(self, security):
        sec = security(MANAGER_PASSWORD="real", ENVIRONMENT="development")
        assert not sec.is_using_fallback_password()


class TestLockout:
    def test_locks_after_the_configured_number_of_attempts(self, security,
                                                           monkeypatch):
        monkeypatch.setenv("MAX_LOGIN_ATTEMPTS", "3")
        sec = security(ENVIRONMENT="test")

        state = {}
        assert sec.register_failed_attempt(state)[0] is False
        assert sec.register_failed_attempt(state)[0] is False
        locked, message = sec.register_failed_attempt(state)
        assert locked and "잠깁니다" in message

        is_locked, remaining = sec.check_lockout(state)
        assert is_locked and remaining > 0

    def test_message_counts_down_remaining_attempts(self, security, monkeypatch):
        monkeypatch.setenv("MAX_LOGIN_ATTEMPTS", "5")
        sec = security(ENVIRONMENT="test")
        _, message = sec.register_failed_attempt({})
        assert "4회" in message

    def test_success_clears_the_counters(self, security):
        sec = security(ENVIRONMENT="test")
        state = {"login_attempts": 3, "lockout_until": 999}
        sec.clear_failed_attempts(state)
        assert state["login_attempts"] == 0
        assert sec.check_lockout(state)[0] is False

    def test_expired_lockout_releases(self, security):
        sec = security(ENVIRONMENT="test")
        state = {"lockout_until": 1}  # far in the past
        assert sec.check_lockout(state)[0] is False


class TestSessionTimeout:
    def test_fresh_session_is_valid(self, security):
        sec = security(ENVIRONMENT="test")
        assert sec.check_session_timeout({})[0] is True

    def test_idle_session_expires_and_logs_out(self, security):
        sec = security(ENVIRONMENT="test")
        state = {"logged_in": True, "last_activity": 0}
        valid, message = sec.check_session_timeout(state)
        assert not valid
        assert state["logged_in"] is False
        assert "자동 로그아웃" in message

    def test_activity_extends_the_session(self, security):
        import time

        sec = security(ENVIRONMENT="test")
        state = {"logged_in": True, "last_activity": time.time() - 5}
        assert sec.check_session_timeout(state)[0] is True
        assert sec.get_session_remaining_time(state) > sec.SESSION_TIMEOUT - 5

    def test_time_formatting(self, security):
        sec = security(ENVIRONMENT="test")
        assert sec.format_session_time(0) == "만료됨"
        assert sec.format_session_time(90) == "1분 30초"
        assert sec.format_session_time(30) == "30초"
