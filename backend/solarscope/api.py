"""HTTP API (FastAPI router) and static frontend wiring, shared by local uvicorn and the HF Space."""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, energy, report, service
from .geo import GeometryError, rect_polygon_lonlat
from .guard import DailyBudget, RateLimiter, check_access_code, client_ip
from .osm import buildings_near, geocode
from .schemas import EstimateRequest, FinanceRequest, LayoutRequest, QuickEstimateRequest, SiteCreate
from .store import SiteStore

try:
    from ._build import BUILD  # written by deployment/deploy_space.py
except ImportError:
    BUILD = "dev"

log = logging.getLogger("solarscope.api")
FRONTEND_DIR = Path(os.getenv("SOLARSCOPE_FRONTEND", Path(__file__).resolve().parents[2] / "frontend"))
MAX_BODY = 600_000  # bytes

limits = {
    "create": RateLimiter(int(os.getenv("RL_CREATE", "120"))),
    "layout": RateLimiter(int(os.getenv("RL_LAYOUT", "120"))),
    "estimate": RateLimiter(int(os.getenv("RL_ESTIMATE", "60"))),
    "lookup": RateLimiter(int(os.getenv("RL_LOOKUP", "120"))),
    "finance": RateLimiter(int(os.getenv("RL_FINANCE", "1200"))),
}
outbound_budget = DailyBudget(int(os.getenv("OUTBOUND_DAILY_BUDGET", "4000")))
cpu_slots = threading.BoundedSemaphore(int(os.getenv("CPU_SLOTS", "2")))


class BodyLimit:
    """Pure-ASGI body cap that also covers chunked uploads (no Content-Length): bytes are counted as
    they stream in, and an HTTPException(413) is raised from receive(), which FastAPI re-raises as-is."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        cl = dict(scope.get("headers") or []).get(b"content-length")
        too_big = {"detail": f"request body too large (max {MAX_BODY // 1000} kB)"}
        if cl and cl.isdigit() and int(cl) > MAX_BODY:
            return await JSONResponse(too_big, status_code=413)(scope, receive, send)
        seen = 0

        async def limited_receive():
            nonlocal seen
            msg = await receive()
            if msg.get("type") == "http.request":
                seen += len(msg.get("body", b""))
                if seen > MAX_BODY:
                    raise HTTPException(413, too_big["detail"])
            return msg

        return await self.app(scope, limited_receive, send)


def _guard(request: Request, bucket: str, what: str) -> None:
    check_access_code(request.headers.get("x-access-code"))
    limits[bucket].check(client_ip(request), what)


def _heavy(fn, *args):
    if not cpu_slots.acquire(timeout=5):
        raise HTTPException(503, "server busy, please retry in a moment")
    try:
        return fn(*args)
    finally:
        cpu_slots.release()


def build_router(store: SiteStore) -> APIRouter:
    r = APIRouter(prefix="/api")

    def _site(sid: str) -> dict:
        s = store.get(sid)
        if not s:
            raise HTTPException(404, "site not found")
        return s

    @r.get("/health")
    def health():
        return {"status": "ok", "version": __version__, "build": BUILD, "sites": store.count(),
                "weather_cache_cells": len(energy._WEATHER_CACHE), "time": time.time()}

    @r.get("/config")
    def config():
        return {"panel_presets": service.PANEL_PRESETS, "currencies": service.CURRENCY_DEFAULTS,
                "version": __version__}

    @r.get("/geocode")
    def api_geocode(request: Request, q: str = Query(..., min_length=3, max_length=200)):
        _guard(request, "lookup", "searches")
        try:
            return {"results": geocode(q), "attribution": "© OpenStreetMap contributors (Nominatim)"}
        except Exception as exc:
            raise HTTPException(502, f"address search unavailable: {type(exc).__name__}") from exc

    @r.get("/buildings")
    def api_buildings(request: Request, lat: float = Query(..., ge=-85, le=85), lon: float = Query(..., ge=-180, le=180),
                      radius: float = Query(60, ge=10, le=150)):
        _guard(request, "lookup", "building lookups")
        try:
            return buildings_near(lat, lon, radius)
        except Exception as exc:
            raise HTTPException(502, f"building footprints unavailable ({exc}); draw the roof instead") from exc

    @r.get("/rectangle")
    def api_rectangle(lat: float = Query(..., ge=-85, le=85), lon: float = Query(..., ge=-180, le=180),
                      length_m: float = Query(..., gt=1, le=200), width_m: float = Query(..., gt=1, le=200),
                      rotation_deg: float = Query(0, ge=-360, le=360)):
        return {"type": "Feature", "properties": {"source": "manual_dims"},
                "geometry": rect_polygon_lonlat(lat, lon, length_m, width_m, rotation_deg)}

    @r.post("/sites")
    def create_site(request: Request, body: SiteCreate):
        _guard(request, "create", "sites")
        try:
            roof, obstacles, summary = service.sanitize_site(body.roof.model_dump(),
                                                             [o.model_dump() for o in body.obstacles])
        except GeometryError as exc:
            raise HTTPException(422, str(exc)) from exc
        rec = store.create({
            "name": body.name, "address": body.address, "roof": roof,
            "obstacles": obstacles,
            "location": {"lat": summary["lat"], "lon": summary["lon"]},
            "summary": summary, "layout": None, "estimate": None,
        })
        return rec

    @r.get("/sites/{sid}")
    def get_site(request: Request, sid: str):
        check_access_code(request.headers.get("x-access-code"))
        return _site(sid)

    @r.post("/sites/{sid}/layout")
    def layout(request: Request, sid: str, body: LayoutRequest):
        _guard(request, "layout", "layout runs")
        site = _site(sid)
        try:
            patch, result = _heavy(service.run_layout, site, body)
        except (GeometryError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        store.update(sid, patch)
        return result

    @r.post("/sites/{sid}/estimate")
    def estimate(request: Request, sid: str, body: EstimateRequest):
        _guard(request, "estimate", "estimates")
        site = _site(sid)
        try:
            # network I/O (weather + PVGIS cross-check) happens outside the CPU slots
            weather, cross = service.prefetch(site, body, allow_network=outbound_budget.take())
            patch, result = _heavy(service.run_estimate, site, body, weather, cross)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        layout_id = (site.get("layout") or {}).get("id")
        if store.update(sid, patch, expect=lambda rec: (rec.get("layout") or {}).get("id") == layout_id) is None:
            raise HTTPException(409, "the layout changed while estimating; run the estimate again")
        return result

    @r.post("/finance")
    def api_finance(request: Request, body: FinanceRequest):
        _guard(request, "finance", "finance updates")
        return service.stateless_finance(body.kwp, body.annual_kwh, body.finance.resolved())

    @r.post("/quick-estimate")
    def quick(request: Request, body: QuickEstimateRequest):
        _guard(request, "estimate", "estimates")
        w = energy.get_weather(body.lat, body.lon, allow_network=outbound_budget.take())
        spec = energy.SystemSpec(kwp=body.kwp, tilt_deg=body.tilt_deg, azimuth_deg=body.azimuth_deg,
                                 losses_pct=body.losses_pct)
        out = _heavy(energy.simulate, body.lat, body.lon, spec, w)
        out.pop("hourly_profile_kw", None)
        return out

    @r.get("/sites/{sid}/report")
    def site_report(request: Request, sid: str, format: str = Query("html", pattern="^(html|json)$")):
        check_access_code(request.headers.get("x-access-code"))
        site = _site(sid)
        if format == "json":
            return site
        if not site.get("layout"):
            raise HTTPException(409, "no layout yet: run POST /api/sites/{id}/layout first")
        return HTMLResponse(report.render(site), headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:",
            "X-Content-Type-Options": "nosniff"})

    return r


def attach_frontend(app: FastAPI) -> None:
    if not FRONTEND_DIR.exists():
        log.warning("frontend directory %s not found; API only", FRONTEND_DIR)
        return
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        page = FRONTEND_DIR / "index.html"
        if not page.exists():
            return HTMLResponse("<h1>SolarScope</h1><p>Frontend not built. API docs: <a href='docs'>/docs</a></p>",
                                status_code=503)
        return FileResponse(page, headers={"Cache-Control": "no-cache"})


def configure(app: FastAPI, store: SiteStore | None = None) -> FastAPI:
    store = store or SiteStore()
    app.add_middleware(BodyLimit)
    app.include_router(build_router(store))
    attach_frontend(app)
    return app


def create_app(store: SiteStore | None = None) -> FastAPI:
    app = FastAPI(title="SolarScope API", version=__version__,
                  description="Rooftop solar suitability, layout optimisation and energy/financial estimates.")
    return configure(app, store)
