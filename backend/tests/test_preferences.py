from fastapi.testclient import TestClient
from backend.app.main import app

client = TestClient(app)


def test_settings_preferences_persist_and_clamp():
    res = client.patch(
        "/api/settings/preferences",
        json={
            "theme": "dark",
            "autoSummarize": False,
            "citationConfidenceThreshold": 1.4,
            "unknownField": "ignored",
        },
    )
    assert res.status_code == 200
    prefs = res.json()["preferences"]
    assert prefs["theme"] == "dark"
    assert prefs["autoSummarize"] is False
    assert prefs["citationConfidenceThreshold"] == 1.0
    assert "unknownField" not in prefs

    # Verify /api/settings and /api/auth/me reflect persisted preferences
    settings_res = client.get("/api/settings")
    assert settings_res.status_code == 200
    assert settings_res.json()["user"]["preferences"]["theme"] == "dark"

    me_res = client.get("/api/auth/me")
    assert me_res.status_code == 200
    assert me_res.json()["user"]["preferences"]["theme"] == "dark"

    # Restore defaults so demo state stays clean
    reset_res = client.patch(
        "/api/settings/preferences",
        json={
            "theme": "system",
            "autoSummarize": True,
            "citationConfidenceThreshold": 0.85,
        },
    )
    assert reset_res.status_code == 200
