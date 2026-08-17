"""
End-to-end smoke tests for the Streamlit app.

These run the real script through Streamlit's test harness. Their job is to
catch the class of failure that unit tests cannot: a duplicate widget key, a
bad import, or an unguarded exception that takes down the whole page. The v2
app crashed with ``DuplicateWidgetID`` as soon as the Sales tab rendered,
and nothing in the repo would have caught it.
"""

import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

APP_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app-en.py"
)
REPO_DATA = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"
)


@pytest.fixture
def app(tmp_path, monkeypatch):
    """Run the app against an isolated data directory, past the splash screen."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("MANAGER_PASSWORD", "test-password")

    for name in os.listdir(REPO_DATA):
        if name.endswith(".csv"):
            shutil.copy2(os.path.join(REPO_DATA, name), tmp_path / name)

    # config reads the environment once, at import time. Another test module
    # may already have imported it, so reload it (and everything holding a
    # reference to its values) before the app script picks it up.
    reload_app_modules()

    harness = AppTest.from_file(APP_PATH, default_timeout=60)
    harness.session_state["splash_shown"] = True
    return harness


def reload_app_modules():
    """Re-import config and its dependents against the current environment."""
    import importlib

    import config

    importlib.reload(config)
    for name in ("core.storage", "core.units", "core.logic", "utils.security"):
        module = sys.modules.get(name)
        if module is not None:
            importlib.reload(module)


def assert_no_exception(harness):
    """Fail with the actual Streamlit error text rather than a bare assert."""
    if harness.exception:
        pytest.fail(
            "App raised: "
            + "\n".join(str(e.value) for e in harness.exception)
        )


class TestAppRuns:
    def test_app_renders_without_exception(self, app):
        """Regression: DuplicateWidgetID on `log_branch` crashed every run."""
        app.run()
        assert_no_exception(app)

    def test_all_nine_tabs_are_present(self, app):
        app.run()
        assert_no_exception(app)
        assert len(app.tabs) == 9

    def test_second_run_is_stable(self, app):
        """A rerun must not trip over session state left by the first."""
        app.run()
        app.run()
        assert_no_exception(app)


class TestWidgetKeys:
    def test_no_duplicate_widget_keys_at_runtime(self, app):
        """Streamlit raises on duplicates, so a clean run proves uniqueness."""
        app.run()
        assert_no_exception(app)

        keys = [w.key for w in app.selectbox if w.key]
        assert len(keys) == len(set(keys)), f"duplicate selectbox keys: {keys}"


class TestManagerGate:
    def test_manager_tabs_require_login(self, app):
        """v2 left Register/Edit ungated despite being labelled manager-only."""
        app.run()
        assert_no_exception(app)
        warnings = [w.value for w in app.warning]
        assert any("관리자 로그인" in str(w) for w in warnings)

    def test_login_with_the_configured_password_succeeds(self, app):
        app.run()
        assert_no_exception(app)

        password_inputs = [w for w in app.text_input
                           if (w.key or "").startswith("login_pw_")]
        assert password_inputs, "expected a login form"

        password_inputs[0].set_value("test-password").run()
        assert_no_exception(app)

        buttons = [b for b in app.button if (b.key or "").startswith("login_btn_")]
        if buttons:
            buttons[0].click().run()
            assert_no_exception(app)
            assert app.session_state["logged_in"] is True

    def test_wrong_password_does_not_log_in(self, app):
        app.run()
        password_inputs = [w for w in app.text_input
                           if (w.key or "").startswith("login_pw_")]
        password_inputs[0].set_value("wrong").run()

        buttons = [b for b in app.button if (b.key or "").startswith("login_btn_")]
        if buttons:
            buttons[0].click().run()
            assert_no_exception(app)
            assert app.session_state["logged_in"] is False


class TestEmptyDataResilience:
    def test_runs_with_no_data_files_at_all(self, tmp_path, monkeypatch):
        """A brand-new install must render, not crash on missing CSVs."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path / "blank"))
        monkeypatch.setenv("ENVIRONMENT", "test")
        reload_app_modules()

        harness = AppTest.from_file(APP_PATH, default_timeout=60)
        harness.session_state["splash_shown"] = True
        harness.run()
        assert_no_exception(harness)


class TestSplash:
    def test_splash_shows_before_entry(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("ENVIRONMENT", "test")
        reload_app_modules()

        harness = AppTest.from_file(APP_PATH, default_timeout=60)
        harness.run()
        assert_no_exception(harness)
        # The splash halts the script, so the tab strip is never built.
        assert len(harness.tabs) == 0
