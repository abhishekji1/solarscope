import math

import numpy as np
import pytest
from shapely import affinity
from shapely.geometry import Polygon, box, shape

from solarscope import layout, shading
from solarscope.geo import GeometryError, LocalFrame, polygon_from_geojson, rect_polygon_lonlat

LAT, LON = 11.0168, 76.9558
SPEC = layout.PanelSpec()


def test_rectangle_roundtrip_area():
    gj = rect_polygon_lonlat(LAT, LON, 14, 10, 30)
    poly = polygon_from_geojson(gj)
    local = LocalFrame(LAT, LON).to_local(poly)
    assert local.area == pytest.approx(140, rel=1e-3)


@pytest.mark.parametrize("bad", [
    None,
    {"type": "Point", "coordinates": [0, 0]},
    {"type": "Polygon", "coordinates": [[[0, 0], [1, 1]]]},
    {"type": "Polygon", "coordinates": [[[500, 0], [501, 0], [501, 1], [500, 0]]]},
])
def test_invalid_geometry_rejected(bad):
    with pytest.raises(GeometryError):
        polygon_from_geojson(bad)


def test_bowtie_rejected_but_small_spike_repaired():
    bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [0.001, 0.001], [0.001, 0], [0, 0.001], [0, 0]]]}
    with pytest.raises(GeometryError):
        polygon_from_geojson(bowtie)
    # a tiny self-intersecting loop on an otherwise good outline is repaired, keeping the main shape
    spiky = {"type": "Polygon", "coordinates": [[[0, 0], [0.001, 0], [0.001, 0.001], [0.0005, 0.001],
                                                 [0.00052, 0.00102], [0.00048, 0.00102], [0.0005, 0.001],
                                                 [0, 0.001], [0, 0]]]}
    poly = polygon_from_geojson(spiky)
    assert poly.is_valid and poly.area == pytest.approx(1e-6, rel=0.05)


def test_random_self_intersecting_input_is_fast():
    import time

    rng = np.random.default_rng(0)
    pts = (rng.random((1500, 2)) * 0.001 + [77, 28]).tolist()
    pts.append(pts[0])
    t = time.perf_counter()
    with pytest.raises(GeometryError):
        polygon_from_geojson({"type": "Polygon", "coordinates": [pts]})
    assert time.perf_counter() - t < 5


def test_antimeridian_rejected_with_clear_message():
    poly = {"type": "Polygon", "coordinates": [[[179.9999, 0], [-179.9999, 0], [-179.9999, 0.0001], [179.9999, 0.0001],
                                                [179.9999, 0]]]}
    with pytest.raises(GeometryError, match="antimeridian"):
        polygon_from_geojson(poly)


def test_usable_area_setback_and_obstacle():
    roof = box(0, 0, 10, 8)
    usable, excl = layout.usable_area(roof, [(box(4, 3, 6, 5), 1.0)], [], setback_m=0.5, clearance_m=0.25)
    expected = 9 * 7 - 2.5 * 2.5
    assert usable.area == pytest.approx(expected, rel=1e-6)
    assert excl.area == pytest.approx(roof.area - expected, rel=1e-6)


def _check_layout(res, usable):
    assert len(res.panels) == res.shade.size
    for p in res.panels:
        assert usable.buffer(1e-6).contains(p), "panel outside usable area"
    # no overlaps (allow numerical touching)
    for i, a in enumerate(res.panels):
        for b in res.panels[i + 1:]:
            assert a.intersection(b).area < 1e-6


@pytest.mark.parametrize("algo", ["grid", "offset", "row_shift", "cpsat", "auto"])
def test_layouts_are_feasible(algo):
    roof = Polygon([(-8, -6), (8, -6), (8, 2), (0, 2), (0, 7), (-8, 7)])
    obs = [(box(1, -3, 3, -1), 1.5)]
    usable, _ = layout.usable_area(roof, obs, [], 0.6, 0.3)
    res = layout.optimise_layout(usable, roof, LAT, LON, SPEC, layout.Mounting(kind="flush", tilt_deg=0), obs, algo)
    assert len(res.panels) > 10
    _check_layout(res, usable)


def test_optimiser_beats_naive_grid():
    roof = Polygon([(-8, -6), (8, -6), (8, 2), (0, 2), (0, 7), (-8, 7)])
    usable, _ = layout.usable_area(roof, [(box(1, -3, 3, -1), 1.5)], [], 0.6, 0.3)
    m = layout.Mounting(kind="flush", tilt_deg=0, azimuth_mode="manual", azimuth_deg=180)
    counts = {a: len(layout.optimise_layout(usable, roof, LAT, LON, SPEC, m, [], a).panels)
              for a in ("grid", "row_shift", "cpsat")}
    assert counts["cpsat"] >= counts["row_shift"] >= counts["grid"]
    assert counts["cpsat"] > counts["grid"]


def test_rack_rows_respect_shading_gap():
    roof = box(-10, -10, 10, 10)
    usable, _ = layout.usable_area(roof, [], [], 0.5, 0.3)
    m = layout.Mounting(kind="rack", tilt_deg=20, azimuth_mode="manual", azimuth_deg=180)
    spec = layout.PanelSpec(orientation="portrait")
    res = layout.optimise_layout(usable, roof, 28.6, 77.2, spec, m, [], "row_shift")
    expected_gap = shading.row_gap_for_racks(28.6, 77.2, 20, 180, spec.length_m)
    assert res.row_gap_m == pytest.approx(expected_gap)
    assert res.row_pitch_m == pytest.approx(spec.length_m * math.cos(math.radians(20)) + expected_gap)
    assert 0.5 < expected_gap < 2.5  # Delhi winter sun: a substantial gap is needed


def test_target_kwp_and_rotated_roof():
    roof = affinity.rotate(box(-7, -5, 7, 5), 33, origin=(0, 0))
    usable, _ = layout.usable_area(roof, [], [], 0.6, 0.3)
    m = layout.Mounting(kind="rack", tilt_deg=10, azimuth_mode="auto")
    res = layout.optimise_layout(usable, roof, LAT, LON, SPEC, m, [], "row_shift", max_panels=6)
    assert len(res.panels) == 6
    _check_layout(res, usable)


def test_empty_usable_area_gives_no_panels():
    roof = box(0, 0, 2, 2)
    usable, _ = layout.usable_area(roof, [], [], 0.6, 0.3)
    res = layout.optimise_layout(usable, roof, LAT, LON, SPEC, layout.Mounting(), [], "auto")
    assert res.panels == []


def test_roof_too_large_rejected():
    with pytest.raises(ValueError):
        layout.usable_area(box(0, 0, 200, 200), [], [], 0.5, 0.3)


# ---------------------------------------------------------------- shading
def test_extruded_shadow_geometry():
    obstacle = box(0, 0, 1, 1)
    s = shading.extruded_shadow(obstacle, 2.0, 45.0, 180.0)  # sun due south at 45° -> 2 m shadow to the north
    minx, miny, maxx, maxy = s.bounds
    assert (minx, miny, maxx) == pytest.approx((0, 0, 1))
    assert maxy == pytest.approx(3.0)
    assert s.area == pytest.approx(3.0)


def test_shadow_of_ring_obstacle_is_not_filled():
    roof = box(0, 0, 10, 10)
    ring = layout.parapet_obstacles(roof, 1.0)
    assert ring and ring[0][0].area < 10  # thin ring, not the full roof
    s = shading.extruded_shadow(ring[0][0], 1.0, 60.0, 180.0)
    assert s.area < 0.5 * roof.area


def test_panels_north_of_obstacle_are_shaded_in_northern_hemisphere():
    samples = shading.sun_samples(28.6, 77.2, 0.0, 180.0, 60)
    obstacles = [(box(-1, -1, 1, 1), 3.0)]
    shadows = shading.shadow_set(obstacles, samples)
    north = box(-0.5, 1.5, 0.5, 2.5)
    south = box(-0.5, -2.5, 0.5, -1.5)
    f = shading.shade_fractions([north, south], shadows)
    assert f[0] > 0.2
    assert f[1] < 0.02


def test_no_obstacles_no_shade():
    samples = shading.sun_samples(LAT, LON, 10.0, 180.0, 60)
    assert shading.shade_fractions([box(0, 0, 1, 1)], shading.shadow_set([], samples)).tolist() == [0.0]
    assert abs(samples.weight.sum() - 1) < 1e-9


def test_equator_facing_beats_north_facing_clear_sky():
    south = shading.clear_sky_poa_index(28.6, 77.2, 25, 180)
    north = shading.clear_sky_poa_index(28.6, 77.2, 25, 0)
    assert south > north * 1.15


def test_dominant_edges_follow_rotation():
    roof = affinity.rotate(box(-5, -3, 5, 3), 20, origin=(0, 0))
    az = layout.dominant_edge_azimuths(roof)
    assert any(abs(((a - 160) + 180) % 360 - 180) < 1e-6 for a in az)
    assert np.isfinite(az).all()


def test_shape_roundtrip_lonlat():
    gj = rect_polygon_lonlat(-33.87, 151.21, 8, 6)
    assert shape(gj).is_valid


def test_convex_shadow_fast_path_matches_general_construction():
    obstacle = Polygon([(0, 0), (2, 0), (2.5, 1.5), (1, 2.5), (-0.5, 1.2)])
    fast = shading.extruded_shadow(obstacle, 1.7, 33.0, 123.0)
    # general path via a polygon with a negligible notch (forces the per-edge construction)
    notched = Polygon([(0, 0), (1, 0.0001), (2, 0), (2.5, 1.5), (1, 2.5), (-0.5, 1.2)])
    slow = shading.extruded_shadow(notched, 1.7, 33.0, 123.0)
    assert fast.symmetric_difference(slow).area < 1e-3


def test_rack_cpsat_rows_are_aligned():
    roof = Polygon([(-8, -6), (8, -6), (8, 2), (0, 2), (0, 7), (-8, 7)])
    obs = [(box(1, -3, 3, -1), 1.5)]
    usable, _ = layout.usable_area(roof, obs, [], 0.6, 0.3)
    m = layout.Mounting(kind="rack", tilt_deg=10, azimuth_mode="manual", azimuth_deg=180)
    res = layout.optimise_layout(usable, roof, 28.6, 77.2, SPEC, m, obs, "cpsat")
    ys = sorted({round(p.bounds[1], 3) for p in res.panels})
    gaps = np.diff(ys)
    assert np.all(np.isclose(gaps % res.row_pitch_m, 0, atol=1e-3) | np.isclose(gaps % res.row_pitch_m, res.row_pitch_m, atol=1e-3))


def test_flat_modules_respect_roof_alignment():
    roof = affinity.rotate(box(-9, -5, 9, 5), 30, origin=(0, 0))
    usable, _ = layout.usable_area(roof, [], [], 0.6, 0.3)
    aligned = layout.optimise_layout(usable, roof, 28.6, 77.2, SPEC,
                                     layout.Mounting(kind="flush", tilt_deg=0, azimuth_mode="roof_aligned"), [], "row_shift")
    assert abs(((aligned.azimuth_deg - 150) + 180) % 360 - 180) < 1e-6


def test_north_facing_racks_still_get_a_row_gap():
    assert shading.row_gap_for_racks(28.6, 77.2, 20, 0, 2.278) > 0.3
