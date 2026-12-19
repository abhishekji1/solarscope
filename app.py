"""Hugging Face Space entry point (Gradio SDK, ZeroGPU hardware, Gradio Server mode).

The Space serves the same FastAPI routes and static frontend as the local server: gr.Server *is* a
FastAPI app, so the API router, middleware and SPA are attached to it, and Gradio's launcher binds
the port the Spaces runtime expects. Locally you can also run ``python app.py``; the plain
``uvicorn solarscope.main:app`` path (backend/) needs no Gradio at all.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

try:  # `spaces` must be imported before anything that could initialise CUDA on ZeroGPU
    import spaces
except ImportError:  # local runs without the HF `spaces` package
    spaces = None

import gradio as gr

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from fastapi import HTTPException  # noqa: E402

from solarscope import __version__, energy, guard  # noqa: E402
from solarscope.api import configure, limits, outbound_budget  # noqa: E402
from solarscope.guard import check_access_code  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

if spaces is not None:
    # ZeroGPU refuses to start a Space without at least one @spaces.GPU function. SolarScope is
    # CPU-only (geometry, OR-Tools, pvlib), so this placeholder is never called by the app.
    @spaces.GPU(duration=5)
    def _zerogpu_placeholder() -> int:
        return 0


server = gr.Server(title="SolarScope", version=__version__,
                   description="Rooftop solar suitability, layout optimisation and energy/financial estimates.")
configure(server)


@server.api(name="quick_estimate")
def quick_estimate(lat: float, lon: float, kwp: float, tilt_deg: float = 12.0, azimuth_deg: float = 180.0,
                   request: gr.Request = None) -> dict:
    """Annual/monthly PV energy for a system at a location (pvlib + PVGIS TMY). Usable from gradio_client."""
    if not (-85 <= lat <= 85 and -180 <= lon <= 180 and 0 < kwp <= 1000 and 0 <= tilt_deg <= 60):
        raise gr.Error("lat/lon out of range, kwp must be in (0, 1000] and tilt in [0, 60]")
    # same abuse guards as the REST endpoint
    headers = dict(request.headers) if request is not None else {}
    try:
        check_access_code(headers.get("x-access-code"))
        fwd = headers.get("x-forwarded-for", "")
        hops = [h.strip() for h in fwd.split(",") if h.strip()]
        ip = hops[max(0, len(hops) - guard.TRUSTED_PROXY_HOPS)] if hops and guard.TRUSTED_PROXY_HOPS else \
            (request.client.host if request is not None and request.client else "unknown")
        limits["estimate"].check(ip, "estimates")
    except HTTPException as exc:
        raise gr.Error(str(exc.detail)) from exc
    w = energy.get_weather(lat, lon, allow_network=outbound_budget.take())
    r = energy.simulate(lat, lon, energy.SystemSpec(kwp=kwp, tilt_deg=tilt_deg, azimuth_deg=azimuth_deg % 360), w)
    return {k: r[k] for k in ("annual_kwh", "monthly_kwh", "specific_yield_kwh_per_kwp", "performance_ratio",
                              "weather_source")}


if __name__ == "__main__":
    server.launch()
