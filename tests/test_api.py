import pytest
from fastapi.testclient import TestClient

from solarscope import api as api_mod
from solarscope.api import create_app
from solarscope.geo import rect_polygon_lonlat
from solarscope.guard import RateLimiter
from solarscope.store import SiteStore

LAT, LON = 11.0168, 76.9558


@pytest.fixture()
def client():
    return TestClient(create_app(SiteStore(":memory:")))


def _site_body():
    return {
        "name": "Test <b>house</b>",
        "roof": {"geometry": rect_polygon_lonlat(LAT, LON, 14, 10, 12), "source": "drawn", "roof_type": "flat",
                 "parapet_height_m": 0.9},
        "obstacles": [{"geometry": rect_polygon_lonlat(LAT + 2e-5, LON + 2e-5, 2, 2, 12), "height_m": 1.8,
                       "kind": "tank"}],
    }


def test_full_flow(client):
    r = client.post("/api/sites", json=_site_body())
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert r.json()["summary"]["roof_area_m2"] == pytest.approx(140, rel=1e-3)

    r = client.post(f"/api/sites/{sid}/layout", json={"mounting": {"tilt_deg": 12}})
    assert r.status_code == 200, r.text
    lay = r.json()
    m = lay["metrics"]
    assert m["panel_count"] >= 20
    assert m["kwp"] == pytest.approx(m["panel_count"] * 0.55)
    assert len(lay["panels"]["features"]) == m["panel_count"]
    assert lay["shade_map"]["features"], "obstacle + parapet should produce shade cells"
    assert m["usable_area_m2"] < m["roof_area_m2"]

    r = client.post(f"/api/sites/{sid}/estimate", json={"finance": {"currency": "INR"}})
    assert r.status_code == 200, r.text
    est = r.json()
    assert est["energy"]["annual_kwh"] > 10000
    assert est["energy"]["weather_confidence"] == "low"  # offline fallback in tests
    assert est["finance"]["subsidy"] == 78000
    assert est["uncertainty"]["p90_kwh"] < est["energy"]["annual_kwh"]

    site = client.get(f"/api/sites/{sid}").json()
    assert site["estimate"]["energy"]["annual_kwh"] == est["energy"]["annual_kwh"]

    html = client.get(f"/api/sites/{sid}/report")
    assert html.status_code == 200
    assert "<b>house</b>" not in html.text and "&lt;b&gt;house&lt;/b&gt;" in html.text  # escaped
    assert "Preliminary estimate" in html.text
    assert client.get(f"/api/sites/{sid}/report?format=json").json()["id"] == sid


def test_layout_change_invalidates_estimate(client):
    sid = client.post("/api/sites", json=_site_body()).json()["id"]
    client.post(f"/api/sites/{sid}/layout", json={})
    client.post(f"/api/sites/{sid}/estimate", json={})
    client.post(f"/api/sites/{sid}/layout", json={"setback_m": 1.0})
    assert client.get(f"/api/sites/{sid}").json()["estimate"] is None


def test_pitched_roof_uses_face_orientation(client):
    body = _site_body()
    body["roof"].update(roof_type="pitched", pitch_deg=25, face_azimuth_deg=135)
    body["obstacles"] = []
    sid = client.post("/api/sites", json=body).json()["id"]
    m = client.post(f"/api/sites/{sid}/layout", json={}).json()["metrics"]
    assert m["mounting"] == "flush" and m["tilt_deg"] == 25 and m["azimuth_deg"] == 135


def test_target_kwp_caps_panels(client):
    sid = client.post("/api/sites", json=_site_body()).json()["id"]
    m = client.post(f"/api/sites/{sid}/layout", json={"target_kwp": 3.0}).json()["metrics"]
    assert m["panel_count"] == 5 and m["kwp"] == pytest.approx(2.75)


def test_estimate_requires_layout(client):
    sid = client.post("/api/sites", json=_site_body()).json()["id"]
    assert client.post(f"/api/sites/{sid}/estimate", json={}).status_code == 422
    assert client.get(f"/api/sites/{sid}/report").status_code == 409


def test_errors(client):
    assert client.get("/api/sites/nope").status_code == 404
    bad = {"roof": {"geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 1]]]}}}
    assert client.post("/api/sites", json=bad).status_code == 422
    tiny = {"roof": {"geometry": rect_polygon_lonlat(LAT, LON, 1.5, 1.5)}}
    assert client.post("/api/sites", json=tiny).status_code == 422
    huge = {"roof": {"geometry": rect_polygon_lonlat(LAT, LON, 200, 150)}}
    assert client.post("/api/sites", json=huge).status_code == 422
    assert client.post("/api/finance", json={"kwp": -1, "annual_kwh": 5}).status_code == 422


def test_body_limit(client):
    big = "x" * 700_000
    r = client.post("/api/finance", content=big, headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_rate_limit(client, monkeypatch):
    monkeypatch.setitem(api_mod.limits, "finance", RateLimiter(2))
    body = {"kwp": 5, "annual_kwh": 7000}
    assert client.post("/api/finance", json=body).status_code == 200
    assert client.post("/api/finance", json=body).status_code == 200
    r = client.post("/api/finance", json=body)
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_config_and_rectangle(client):
    cfg = client.get("/api/config").json()
    assert cfg["panel_presets"] and "INR" in cfg["currencies"]
    f = client.get("/api/rectangle", params={"lat": LAT, "lon": LON, "length_m": 10, "width_m": 8}).json()
    assert f["geometry"]["type"] == "Polygon"


def test_quick_estimate(client):
    r = client.post("/api/quick-estimate", json={"lat": LAT, "lon": LON, "kwp": 3})
    assert r.status_code == 200 and r.json()["annual_kwh"] > 2500


@pytest.mark.live
def test_live_lookups(client):
    g = client.get("/api/geocode", params={"q": "Coimbatore"})
    assert g.status_code == 200 and g.json()["results"]
    b = client.get("/api/buildings", params={"lat": LAT, "lon": LON})
    assert b.status_code in (200, 502)


def test_chunked_body_limit(client):
    def gen():
        yield b'{"kwp": 5, "annual_kwh": 7000, "junk": "'
        for _ in range(80):
            yield b"A" * 10_000
        yield b'"}'
    r = client.post("/api/finance", content=gen(), headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_stored_geometry_is_sanitised(client):
    body = _site_body()
    body["roof"]["geometry"]["junk"] = "x" * 1000
    rec = client.post("/api/sites", json=body).json()
    assert set(rec["roof"]["geometry"]) == {"type", "coordinates"}


def test_obstacle_must_touch_roof(client):
    body = _site_body()
    body["obstacles"][0]["geometry"] = rect_polygon_lonlat(-40, -70, 2, 2)
    r = client.post("/api/sites", json=body)
    assert r.status_code == 422 and "does not touch" in r.json()["detail"]


def test_estimate_rejected_if_layout_changed_meanwhile(client, monkeypatch):
    from solarscope import service

    sid = client.post("/api/sites", json=_site_body()).json()["id"]
    client.post(f"/api/sites/{sid}/layout", json={})
    real = service.run_estimate

    def racing(site, req, weather=None, cross=None):
        out = real(site, req, weather, cross)
        client.post(f"/api/sites/{sid}/layout", json={"setback_m": 2.0})  # concurrent layout change
        return out

    monkeypatch.setattr(service, "run_estimate", racing)
    assert client.post(f"/api/sites/{sid}/estimate", json={}).status_code == 409
    assert client.get(f"/api/sites/{sid}").json()["estimate"] is None


def test_report_has_csp(client):
    sid = client.post("/api/sites", json=_site_body()).json()["id"]
    client.post(f"/api/sites/{sid}/layout", json={})
    r = client.get(f"/api/sites/{sid}/report")
    assert "default-src 'none'" in r.headers["content-security-policy"]
