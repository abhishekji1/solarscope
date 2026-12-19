import pytest
from fastapi import HTTPException
from starlette.requests import Request

from solarscope import guard, osm


def _geom(pts):
    return [{"lon": x, "lat": y} for x, y in pts]


def test_relation_with_split_outer_and_courtyard():
    el = {"type": "relation", "id": 1, "members": [
        {"role": "outer", "geometry": _geom([(0, 0), (0.001, 0), (0.001, 0.001)])},
        {"role": "outer", "geometry": _geom([(0.001, 0.001), (0, 0.001), (0, 0)])},
        {"role": "inner", "geometry": _geom([(0.0004, 0.0004), (0.0006, 0.0004), (0.0006, 0.0006),
                                             (0.0004, 0.0006), (0.0004, 0.0004)])},
    ]}
    polys = osm._relation_polygons(el)
    assert len(polys) == 1
    assert len(polys[0].interiors) == 1
    assert polys[0].area == pytest.approx(1e-6 - 4e-8, rel=1e-6)


def _req(xff=None, host="10.0.0.1"):
    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    return Request({"type": "http", "headers": headers, "client": (host, 1234)})


def test_client_ip_uses_rightmost_trusted_hop(monkeypatch):
    monkeypatch.setattr(guard, "TRUSTED_PROXY_HOPS", 1)
    assert guard.client_ip(_req("6.6.6.6, 1.2.3.4")) == "1.2.3.4"  # spoofed left entry ignored
    assert guard.client_ip(_req("1.2.3.4")) == "1.2.3.4"
    monkeypatch.setattr(guard, "TRUSTED_PROXY_HOPS", 2)
    assert guard.client_ip(_req("6.6.6.6, 1.2.3.4, 10.1.1.1")) == "1.2.3.4"
    monkeypatch.setattr(guard, "TRUSTED_PROXY_HOPS", 0)
    assert guard.client_ip(_req("6.6.6.6")) == "10.0.0.1"


def test_rate_limiter_bounded_memory():
    rl = guard.RateLimiter(limit=1, max_keys=100)
    for i in range(1000):
        rl.check(f"k{i}", "x")
    assert len(rl._hits) <= 100
    with pytest.raises(HTTPException):
        rl.check("k999", "x")
