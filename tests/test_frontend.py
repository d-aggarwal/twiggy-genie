from fastapi.testclient import TestClient

import app.main as main


def test_built_frontend_fallback_does_not_intercept_api(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<html>twiggy</html>", encoding="utf-8")
    monkeypatch.setattr(main, "WEB_DIST", tmp_path)

    client = TestClient(main.app)
    assert client.get("/").text == "<html>twiggy</html>"
    assert client.get("/profile").text == "<html>twiggy</html>"
    assert client.get("/api/health").json() == {"ok": True}
