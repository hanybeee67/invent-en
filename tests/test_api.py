"""POS API tests, focused on the auth posture and branch resolution."""

import importlib
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient


@pytest.fixture
def api(tmp_path, monkeypatch):
    """Build a test client with a chosen environment."""

    def _build(**env):
        for key in ("INTERNAL_API_KEY", "ENVIRONMENT", "API_ALLOWED_ORIGINS"):
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        for key, value in env.items():
            monkeypatch.setenv(key, value)

        import config as config_module

        importlib.reload(config_module)
        import core.storage, core.logic

        importlib.reload(core.storage)
        importlib.reload(core.logic)
        import api_server

        importlib.reload(api_server)
        return TestClient(api_server.app)

    yield _build

    import config as config_module

    importlib.reload(config_module)


class TestHealth:
    def test_open_without_auth(self, api):
        client = api(ENVIRONMENT="test")
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    def test_reports_whether_auth_is_configured(self, api):
        client = api(ENVIRONMENT="production", INTERNAL_API_KEY="k")
        assert client.get("/api/health").json()["auth_configured"] is True

    def test_surfaces_configuration_warnings(self, api):
        client = api(ENVIRONMENT="production")
        assert client.get("/api/health").json()["warnings"]


class TestAuthentication:
    def test_production_without_a_key_refuses_to_serve(self, api):
        """v2 served these endpoints unauthenticated when the key was unset."""
        client = api(ENVIRONMENT="production")
        response = client.get("/api/menus")
        assert response.status_code == 503
        assert "INTERNAL_API_KEY" in response.json()["detail"]

    def test_wrong_key_is_rejected(self, api):
        client = api(ENVIRONMENT="production", INTERNAL_API_KEY="right")
        assert client.get("/api/menus", headers={"X-API-Key": "wrong"}).status_code == 401

    def test_missing_key_is_rejected(self, api):
        client = api(ENVIRONMENT="production", INTERNAL_API_KEY="right")
        assert client.get("/api/menus").status_code == 401

    def test_correct_key_is_accepted(self, api):
        client = api(ENVIRONMENT="production", INTERNAL_API_KEY="right")
        assert client.get("/api/menus", headers={"X-API-Key": "right"}).status_code == 200

    def test_write_endpoint_is_protected(self, api):
        client = api(ENVIRONMENT="production", INTERNAL_API_KEY="right")
        response = client.post(
            "/api/inventory/out",
            json={"branch_id": 1, "items": [{"item_id": "치킨머커니", "qty": 1}]},
        )
        assert response.status_code == 401


class TestDocsExposure:
    def test_docs_hidden_in_production(self, api):
        client = api(ENVIRONMENT="production", INTERNAL_API_KEY="k")
        assert client.get("/docs").status_code == 404

    def test_docs_available_in_development(self, api):
        client = api(ENVIRONMENT="development")
        assert client.get("/docs").status_code == 200


class TestBranchResolution:
    def test_unknown_branch_id_is_a_400(self, api):
        """v2 silently deducted from the first branch on an unknown id."""
        client = api(ENVIRONMENT="development")
        response = client.get("/api/inventory/alerts", params={"branch_id": 999})
        assert response.status_code == 400
        assert "알 수 없는 branch_id" in response.json()["detail"]

    def test_known_branch_id_resolves(self, api):
        client = api(ENVIRONMENT="development")
        response = client.get("/api/inventory/alerts", params={"branch_id": 1})
        assert response.status_code == 200
        assert response.json()["branch"] == "동탄"

    def test_branch_map_is_overridable_by_env(self, api, monkeypatch):
        monkeypatch.setenv("BRANCH_ID_MAP", "9:양재")
        client = api(ENVIRONMENT="development")
        assert client.get(
            "/api/inventory/alerts", params={"branch_id": 9}
        ).json()["branch"] == "양재"
        monkeypatch.delenv("BRANCH_ID_MAP")


class TestRequestValidation:
    def test_zero_quantity_is_rejected(self, api):
        client = api(ENVIRONMENT="development")
        response = client.post(
            "/api/inventory/out",
            json={"branch_id": 1, "items": [{"item_id": "치킨머커니", "qty": 0}]},
        )
        assert response.status_code == 422

    def test_empty_item_list_is_rejected(self, api):
        client = api(ENVIRONMENT="development")
        response = client.post(
            "/api/inventory/out", json={"branch_id": 1, "items": []}
        )
        assert response.status_code == 422

    def test_unknown_menu_is_reported_not_crashed(self, api):
        client = api(ENVIRONMENT="development")
        response = client.post(
            "/api/inventory/out",
            json={"branch_id": 1, "items": [{"item_id": "없는메뉴", "qty": 1}]},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["success"] is False
        assert body["errors"]


class TestRecipeEndpoint:
    def test_unknown_menu_returns_404(self, api):
        client = api(ENVIRONMENT="development")
        response = client.get(
            "/api/recipe/ingredients", params={"menuId": "없는메뉴"}
        )
        assert response.status_code == 404
