"""Physical PV energy model (pvlib) with tiered weather sources and an independent PVGIS cross-check.

Weather source order (first that answers wins, cached per ~1 km cell):
1. PVGIS typical meteorological year (satellite SARAH / ERA5, includes terrain horizon)
2. NASA POWER hourly data for the last complete year
3. Offline clear-sky (Ineichen) scaled by a cloudiness factor – flagged as low confidence

Model chain: solar position -> Perez transposition -> Faiman cell temperature ->
PVWatts DC (temperature coefficient) -> obstacle shading on beam -> system losses ->
PVWatts inverter (DC/AC ratio clipping).
"""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass, field

import httpx
import pandas as pd
import pvlib

log = logging.getLogger("solarscope.energy")

PVGIS_URL = "https://re.jrc.ec.europa.eu/api/v5_3/"
HTTP_TIMEOUT = 25
_WEATHER_CACHE: dict[tuple[float, float], Weather] = {}
_CACHE_LOCK = threading.Lock()
MAX_CACHE = 256


@dataclass
class Weather:
    data: pd.DataFrame  # ghi, dni, dhi, temp_air, wind_speed (UTC index, 8760 rows)
    source: str
    confidence: str  # high | medium | low
    fetched_at: float = field(default_factory=time.time)


@dataclass
class SystemSpec:
    kwp: float
    tilt_deg: float
    azimuth_deg: float
    losses_pct: float = 14.0  # soiling, wiring, mismatch, availability, LID, nameplate
    gamma_pdc: float = -0.0034  # 1/°C (typical mono PERC / TOPCon)
    inverter_eff: float = 0.965
    dc_ac_ratio: float = 1.15
    albedo: float = 0.2
    mounting: str = "rack"  # rack (open rear, cooler) | flush (close to roof, hotter)
    shade_beam_loss: float = 0.0  # mean irradiance-weighted beam loss from obstacles (0..1)
    dc_model: str = "huld"  # huld (PVGIS c-Si model, includes low-light behaviour) | pvwatts (linear)


def _cell_key(lat: float, lon: float) -> tuple[float, float]:
    return (round(lat * 100) / 100, round(lon * 100) / 100)


def _is_client_error(exc: Exception) -> bool:
    resp = getattr(exc, "response", None)
    code = getattr(resp, "status_code", None)
    return code is not None and 400 <= int(code) < 500 and int(code) != 429


def _retry(fn, attempts: int = 3, base_delay: float = 1.5):
    """Bounded retry with backoff for transient errors only. 4xx answers (e.g. PVGIS 'location over the
    sea') are permanent and re-raised at once; there is no sleep after the final attempt."""
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:
            if _is_client_error(exc) or i == attempts - 1:
                raise
            transient = isinstance(exc, (httpx.TransportError, ConnectionError, TimeoutError, OSError)) or \
                type(exc).__name__ in ("ConnectionError", "Timeout", "ReadTimeout", "ChunkedEncodingError", "HTTPError")
            if not transient:
                raise
        time.sleep(base_delay * (2 ** i))


def _fetch_pvgis(lat: float, lon: float) -> pd.DataFrame:
    df, _meta = _retry(lambda: pvlib.iotools.get_pvgis_tmy(lat, lon, url=PVGIS_URL, timeout=HTTP_TIMEOUT,
                                                            map_variables=True))
    return df[["ghi", "dni", "dhi", "temp_air", "wind_speed"]]


def _fetch_nasa(lat: float, lon: float) -> pd.DataFrame:
    year = pd.Timestamp.utcnow().year - 1
    df, _meta = pvlib.iotools.get_nasa_power(lat, lon, f"{year}-01-01", f"{year}-12-31")
    df = df[["ghi", "dni", "dhi", "temp_air", "wind_speed"]].clip(lower=-50)
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    # NASA POWER hourly values are labelled at the interval start: shift to mid-interval so the solar
    # position matches the averaging period
    df.index = df.index + pd.Timedelta(minutes=30)
    return df.fillna(0)


def _synthetic(lat: float, lon: float) -> pd.DataFrame:
    times = pd.date_range("1990-01-01", "1990-12-31 23:00", freq="h", tz="UTC")
    loc = pvlib.location.Location(lat, lon)
    cs = loc.get_clearsky(times, model="ineichen")
    k = 0.75  # generic cloudiness factor
    df = pd.DataFrame({"ghi": cs["ghi"] * k, "dni": cs["dni"] * k * 0.85, "dhi": cs["dhi"] * 1.1})
    df["temp_air"] = 25.0
    df["wind_speed"] = 1.5
    return df


LOW_CONFIDENCE_TTL_S = 600  # offline fallbacks are retried after 10 minutes


def get_weather(lat: float, lon: float, allow_network: bool = True) -> Weather:
    key = _cell_key(lat, lon)
    with _CACHE_LOCK:
        hit = _WEATHER_CACHE.get(key)
        if hit is not None and (hit.confidence != "low" or time.time() - hit.fetched_at < LOW_CONFIDENCE_TTL_S
                                or not allow_network):
            return hit
    w = None
    if allow_network:
        for name, fn, conf in (("PVGIS TMY (v5.3)", _fetch_pvgis, "high"),
                               ("NASA POWER hourly", _fetch_nasa, "medium")):
            try:
                df = fn(*key)
                if len(df) >= 8000 and df["ghi"].sum() > 0:
                    w = Weather(df, name, conf)
                    break
            except Exception as exc:  # network, 4xx for sea points, parsing
                log.warning("weather source %s failed: %s", name, exc)
    if w is None:
        w = Weather(_synthetic(*key), "Clear-sky model × 0.75 (offline fallback)", "low")
    with _CACHE_LOCK:
        if len(_WEATHER_CACHE) >= MAX_CACHE:
            _WEATHER_CACHE.pop(next(iter(_WEATHER_CACHE)))
        _WEATHER_CACHE[key] = w
    return w


def simulate(lat: float, lon: float, spec: SystemSpec, weather: Weather) -> dict:
    """Hourly simulation for one typical year. Returns annual/monthly energy and diagnostics."""
    if spec.kwp <= 0:
        raise ValueError("system size must be positive")
    df = weather.data
    times = df.index
    sp = pvlib.solarposition.get_solarposition(times, lat, lon)
    dni_extra = pvlib.irradiance.get_extra_radiation(times)
    airmass = pvlib.atmosphere.get_relative_airmass(sp["apparent_zenith"])
    poa = pvlib.irradiance.get_total_irradiance(
        spec.tilt_deg, spec.azimuth_deg, sp["apparent_zenith"], sp["azimuth"],
        df["dni"], df["ghi"], df["dhi"], dni_extra=dni_extra, airmass=airmass,
        albedo=spec.albedo, model="perez",
    ).fillna(0)
    aoi = pvlib.irradiance.aoi(spec.tilt_deg, spec.azimuth_deg, sp["apparent_zenith"], sp["azimuth"])
    iam = pvlib.iam.physical(aoi).fillna(0)
    beam = poa["poa_direct"].clip(lower=0) * iam * (1 - spec.shade_beam_loss)
    diffuse = (poa["poa_sky_diffuse"] + poa["poa_ground_diffuse"]).clip(lower=0)
    eff_irr = beam + diffuse
    u0, u1 = (25.0, 6.84) if spec.mounting == "rack" else (20.0, 4.5)
    t_cell = pvlib.temperature.faiman(poa["poa_global"], df["temp_air"], df["wind_speed"], u0=u0, u1=u1)
    pdc0 = spec.kwp * 1000.0
    if spec.dc_model == "huld":
        pdc = pvlib.pvarray.huld(eff_irr, t_cell, pdc0, cell_type="cSi", k_version="pvgis5").fillna(0)
    else:
        pdc = pvlib.pvsystem.pvwatts_dc(eff_irr, t_cell, pdc0, spec.gamma_pdc)
    pdc = pdc.clip(lower=0) * (1 - spec.losses_pct / 100.0)
    # pvwatts' pdc0 is the inverter's DC input limit: AC nameplate (kWp / DC-AC ratio) divided by efficiency
    pac_nom = pdc0 / spec.dc_ac_ratio
    pac = pvlib.inverter.pvwatts(pdc, pac_nom / spec.inverter_eff, eta_inv_nom=spec.inverter_eff).clip(lower=0)
    e_hourly = pac.fillna(0) / 1000.0  # kWh per hour step
    annual = float(e_hourly.sum())
    monthly = e_hourly.groupby(e_hourly.index.month).sum().reindex(range(1, 13), fill_value=0)
    poa_annual = float(poa["poa_global"].sum() / 1000.0)
    ghi_annual = float(df["ghi"].sum() / 1000.0)
    shade_unshaded = float((poa["poa_direct"].clip(lower=0) * iam).sum())
    return {
        "annual_kwh": annual,
        "monthly_kwh": [float(x) for x in monthly.values],
        "specific_yield_kwh_per_kwp": annual / spec.kwp,
        "performance_ratio": annual / (spec.kwp * poa_annual) if poa_annual > 0 else 0.0,
        "capacity_factor": annual / (spec.kwp * 8760.0),
        "poa_kwh_m2": poa_annual,
        "ghi_kwh_m2": ghi_annual,
        "peak_ac_kw": float(pac.max() / 1000.0),
        "shading_loss_kwh": float(shade_unshaded * spec.shade_beam_loss / 1000.0 * spec.kwp
                                  * (1 - spec.losses_pct / 100.0)) if spec.shade_beam_loss else 0.0,
        "mean_cell_temp_c_daylight": float(t_cell[poa["poa_global"] > 50].mean()) if (poa["poa_global"] > 50).any() else 0.0,
        "weather_source": weather.source,
        "weather_confidence": weather.confidence,
        "hourly_profile_kw": _avg_day_profile(e_hourly, lon),
    }


def _avg_day_profile(e_hourly: pd.Series, lon: float) -> list[float]:
    """Average-day generation profile by approximate local solar hour (0-23)."""
    local_hour = ((e_hourly.index.hour + lon / 15.0) % 24).astype(int)
    prof = e_hourly.groupby(local_hour).mean().reindex(range(24), fill_value=0)
    return [round(float(x), 4) for x in prof.values]


def uncertainty(annual_kwh: float, weather_confidence: str, geometry_source: str, has_obstacles: bool) -> dict:
    """Combined 1-sigma relative uncertainty and P50/P75/P90 exceedance values.

    Components (relative, 1σ): inter-annual weather variability, irradiance data, model chain,
    roof geometry (footprint-derived roofs carry more), and obstacle-shading simplifications.
    """
    comps = {
        "interannual_weather": 0.045,
        "irradiance_data": {"high": 0.04, "medium": 0.06, "low": 0.15}.get(weather_confidence, 0.08),
        "model_chain": 0.03,
        "roof_geometry": {"drawn": 0.04, "manual_dims": 0.02, "surveyed": 0.01}.get(geometry_source, 0.06),
        "shading_simplification": 0.03 if has_obstacles else 0.01,
    }
    sigma = math.sqrt(sum(v * v for v in comps.values()))
    return {
        "sigma_rel": sigma,
        "components": comps,
        "p50_kwh": annual_kwh,
        "p75_kwh": annual_kwh * (1 - 0.674 * sigma),
        "p90_kwh": annual_kwh * (1 - 1.2816 * sigma),
    }


def pvgis_crosscheck(lat: float, lon: float, kwp: float, tilt: float, azimuth: float, losses_pct: float,
                     inverter_eff: float = 0.965) -> dict | None:
    """Independent estimate from PVGIS PVcalc (its own model chain). Returns None if unavailable.
    PVGIS 'loss' covers all system losses including the inverter, so ours are combined for like-for-like."""
    total_loss = 100.0 * (1 - (1 - losses_pct / 100.0) * inverter_eff)
    params = {
        "lat": round(lat, 5), "lon": round(lon, 5), "peakpower": round(kwp, 3), "loss": round(total_loss, 2),
        "angle": round(tilt, 1), "aspect": round(((azimuth - 180 + 180) % 360) - 180, 1),
        "outputformat": "json", "mountingplace": "free",
    }
    try:
        def call():
            resp = httpx.get(PVGIS_URL + "PVcalc", params=params, timeout=HTTP_TIMEOUT,
                             headers={"User-Agent": "SolarScope/0.1 (rooftop solar estimator)"})
            resp.raise_for_status()
            return resp

        r = _retry(call)
        out = r.json()["outputs"]
        monthly = [float(m["E_m"]) for m in out["monthly"]["fixed"]]
        total = out["totals"]["fixed"]
        return {"annual_kwh": float(total["E_y"]), "monthly_kwh": monthly,
                "interannual_sd_kwh": float(total.get("SD_y", 0.0)), "source": "PVGIS PVcalc v5.3"}
    except Exception as exc:
        log.warning("PVGIS cross-check failed: %s", exc)
        return None
