"""
Authentication for the Everest Inventory System.

What changed in v3 and why
--------------------------
* **PBKDF2 instead of a single SHA-256 round.** One SHA-256 pass over a
  password with a shared static salt is fast enough to brute-force a 4-digit
  or dictionary password in seconds. PBKDF2-HMAC-SHA256 with 200k iterations
  makes each guess expensive. It is in the standard library, so there is no
  new dependency and no native build to fail on Render.

* **Constant-time comparison.** ``==`` on a hash returns as soon as two bytes
  differ, which leaks information about how much of a guess was correct.
  ``hmac.compare_digest`` always takes the same time.

* **Per-password random salt.** The old code used one salt shared by every
  install, so a hash computed once worked against every deployment.

* **Failed-attempt lockout.** Without it, the login form is an unlimited
  online guessing oracle -- especially damaging for a short numeric password.

* **The fallback password is no longer silently accepted.** v2 fell back to
  ``1234`` and printed that password in the in-app Help tab. Now the fallback
  only works outside production, and the app shows a prominent warning until a
  real password is configured.

Configuration
-------------
Set exactly one of these environment variables:

* ``MANAGER_PASSWORD``      -- plain password; hashed in memory on startup.
* ``MANAGER_PASSWORD_HASH`` -- output of ``python -m utils.security <password>``.
  Preferred, because the plain password never appears in the platform's
  environment-variable UI.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from typing import Optional, Tuple

import config

# PBKDF2 parameters. Iterations chosen so a single verification costs roughly
# 100 ms on the Render starter instance -- imperceptible to a user logging in,
# expensive for anyone guessing.
_ALGORITHM = "pbkdf2_sha256"
_ITERATIONS = 200_000
_SALT_BYTES = 16

# The development-only fallback. Never accepted when ENVIRONMENT=production.
_FALLBACK_PASSWORD = "1234"

SESSION_TIMEOUT = config.SESSION_TIMEOUT


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------
def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    """Hash a password into a self-describing string.

    Format: ``pbkdf2_sha256$<iterations>$<b64 salt>$<b64 digest>``. Embedding
    the parameters means stored hashes stay verifiable if the iteration count
    is raised later.
    """
    if salt is None:
        salt = secrets.token_bytes(_SALT_BYTES)

    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _ITERATIONS
    )
    return "$".join(
        [
            _ALGORITHM,
            str(_ITERATIONS),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        ]
    )


def check_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored hash, in constant time."""
    if not password or not stored_hash:
        return False

    try:
        algorithm, iterations, salt_b64, digest_b64 = stored_hash.split("$")
        if algorithm != _ALGORITHM:
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, int(iterations)
        )
    except (ValueError, TypeError):
        return False

    return hmac.compare_digest(candidate, expected)


# ---------------------------------------------------------------------------
# Configured credential
# ---------------------------------------------------------------------------
def _configured_hash() -> Optional[str]:
    """The hash to check against, derived from configuration.

    Prefers a pre-computed MANAGER_PASSWORD_HASH so the plain password never
    has to be stored in the hosting platform's environment settings.
    """
    if config.MANAGER_PASSWORD_HASH:
        return config.MANAGER_PASSWORD_HASH
    if config.MANAGER_PASSWORD:
        return hash_password(config.MANAGER_PASSWORD)
    return None


def verify_password(input_password: str, stored_hash: Optional[str] = None) -> bool:
    """Check a password entered by a user.

    Falls back to the development password only when no credential is
    configured *and* the app is not running in production -- a misconfigured
    production deployment fails closed rather than accepting ``1234``.
    """
    target = stored_hash or _configured_hash()

    if target:
        return check_password(input_password, target)

    if config.IS_PRODUCTION:
        # Fail closed: no password configured means nobody gets in, rather
        # than everybody getting in with a well-known default.
        return False

    return hmac.compare_digest(str(input_password), _FALLBACK_PASSWORD)


def is_using_fallback_password() -> bool:
    """True when the app is running on the insecure development default."""
    return _configured_hash() is None


# ---------------------------------------------------------------------------
# Brute-force lockout
# ---------------------------------------------------------------------------
def register_failed_attempt(session_state) -> Tuple[bool, str]:
    """Record a failed login. Returns ``(is_locked, message)``.

    Lockout is per browser session. It will not stop a determined attacker
    with many sessions, but it does stop the realistic threat here: someone
    sitting at a shop tablet trying numeric passwords by hand.
    """
    attempts = int(session_state.get("login_attempts", 0)) + 1
    session_state["login_attempts"] = attempts

    if attempts >= config.MAX_LOGIN_ATTEMPTS:
        session_state["lockout_until"] = time.time() + config.LOCKOUT_SECONDS
        session_state["login_attempts"] = 0
        return True, (
            f"로그인 {config.MAX_LOGIN_ATTEMPTS}회 실패로 "
            f"{config.LOCKOUT_SECONDS // 60}분간 잠깁니다."
        )

    remaining = config.MAX_LOGIN_ATTEMPTS - attempts
    return False, f"비밀번호가 올바르지 않습니다. (남은 시도 {remaining}회)"


def check_lockout(session_state) -> Tuple[bool, int]:
    """Return ``(is_locked, seconds_remaining)`` for the current session."""
    until = session_state.get("lockout_until", 0)
    remaining = int(until - time.time())
    if remaining > 0:
        return True, remaining
    if until:
        session_state["lockout_until"] = 0
    return False, 0


def clear_failed_attempts(session_state) -> None:
    """Reset the counters after a successful login."""
    session_state["login_attempts"] = 0
    session_state["lockout_until"] = 0


# ---------------------------------------------------------------------------
# Session lifetime
# ---------------------------------------------------------------------------
def check_session_timeout(session_state) -> Tuple[bool, str]:
    """Expire an idle session. Returns ``(is_valid, message)``."""
    if "last_activity" not in session_state:
        session_state["last_activity"] = time.time()
        return True, "Session initialized"

    if not session_state.get("logged_in", False):
        return True, "Not logged in"

    elapsed = time.time() - session_state["last_activity"]
    if elapsed > SESSION_TIMEOUT:
        session_state["logged_in"] = False
        return False, f"{SESSION_TIMEOUT // 60}분간 활동이 없어 자동 로그아웃되었습니다."

    session_state["last_activity"] = time.time()
    return True, "Session active"


def get_session_remaining_time(session_state) -> int:
    """Seconds left before the session expires."""
    if "last_activity" not in session_state:
        return SESSION_TIMEOUT
    return max(0, int(SESSION_TIMEOUT - (time.time() - session_state["last_activity"])))


def format_session_time(seconds: int) -> str:
    """Human-readable countdown, e.g. '25분 30초'."""
    if seconds <= 0:
        return "만료됨"
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes}분 {secs}초" if minutes else f"{secs}초"


# ---------------------------------------------------------------------------
# CLI: generate a hash to paste into the hosting platform
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python -m utils.security <password>")
        print("Set the printed value as MANAGER_PASSWORD_HASH.")
        raise SystemExit(1)

    print(hash_password(sys.argv[1]))
