import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def pytest_configure(config):
    config.addinivalue_line("markers", "live: calls external services (PVGIS, NASA POWER, OSM); opt in with -m live")


def pytest_collection_modifyitems(config, items):
    if "live" in (config.getoption("-m") or ""):
        return
    skip = pytest.mark.skip(reason="live network test (run with -m live)")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def offline_weather(monkeypatch, request):
    """Unit tests never touch the network: weather falls back to the offline clear-sky model."""
    if "live" in request.keywords:
        yield
        return
    from solarscope import energy

    monkeypatch.setattr(energy, "_fetch_pvgis", lambda lat, lon: (_ for _ in ()).throw(ConnectionError("offline")))
    monkeypatch.setattr(energy, "_fetch_nasa", lambda lat, lon: (_ for _ in ()).throw(ConnectionError("offline")))
    monkeypatch.setattr(energy, "pvgis_crosscheck", lambda *a, **k: None)
    energy._WEATHER_CACHE.clear()
    yield
    energy._WEATHER_CACHE.clear()
