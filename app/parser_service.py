from __future__ import annotations

import csv
import json
import math
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request

from geodata_parser_registry import enrich_data_modules, registry_health


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("AGRO_DATA_DIR", BASE_DIR / "data"))
PIPELINE_DIR = DATA_DIR / "pipeline_runs"
PIPELINE_DIR.mkdir(parents=True, exist_ok=True)

RUNS: dict[str, dict[str, Any]] = {}
app = Flask(__name__)


DATA_MODULES = enrich_data_modules(
    [
    {
        "id": "sentinel_clouds",
        "name": "Sentinel-2 Cloud Mask",
        "kind": "Спутниковые данные",
        "resolution": "10-20 м",
        "time_step": "сцены за период",
        "signals": ["cloud_mask", "shadow_mask", "surface_reflectance"],
        "role": "фильтрация облачности и подготовка оптических сцен",
        "mode": "контур GEE API",
    },
    {
        "id": "landsat_qa",
        "name": "Landsat 8 QA",
        "kind": "Спутниковые данные",
        "resolution": "30 м",
        "time_step": "сцены за период",
        "signals": ["cloud_mask", "shadow_mask", "surface_reflectance"],
        "role": "резервный оптический слой и контроль облачности",
        "mode": "контур GEE API",
    },
    {
        "id": "era5_land",
        "name": "ERA5-Land",
        "kind": "Погодные данные",
        "resolution": "0.1°",
        "time_step": "суточная агрегация",
        "signals": ["temperature", "precipitation", "wind", "pressure"],
        "role": "контекст погодных условий и биофизических факторов",
        "mode": "CDS API",
    },
    {
        "id": "dem_terrain",
        "name": "DEM Terrain",
        "kind": "Рельеф",
        "resolution": "30 м",
        "time_step": "без временного измерения",
        "signals": ["slope", "aspect", "curvature", "roughness"],
        "role": "рельефные признаки для табличного контура модели",
        "mode": "GEE DEM + xdem",
    },
    {
        "id": "icesat_atl08",
        "name": "ICESat-2 ATL08",
        "kind": "Лесной покров",
        "resolution": "~100 м вдоль трека",
        "time_step": "нерегулярные проходы",
        "signals": ["canopy_height", "terrain_height", "vegetation_flag"],
        "role": "проверка высоты растительного покрова и лесных зон",
        "mode": "NASA Earthdata",
    },
    {
        "id": "osm_population",
        "name": "OSM + Population",
        "kind": "Контекстные слои",
        "resolution": "векторные объекты",
        "time_step": "актуальный срез",
        "signals": ["roads", "settlements", "industrial_zones", "population_density"],
        "role": "антропогенные признаки: города, дороги, промышленные зоны",
        "mode": "OSM extract",
    },
    ]
)


STAGES = [
    ("queued", "Запрос принят", 4),
    ("validation", "Валидация полигона и периода", 12),
    ("catalog", "Формирование каталога сцен", 24),
    ("satellite", "Получение спутниковых слоёв", 40),
    ("climate", "Получение погодных рядов ERA5-Land", 54),
    ("terrain", "Подготовка рельефных признаков", 68),
    ("context", "Подготовка контекстных слоёв", 82),
    ("dataset", "Сборка единого пакета признаков", 94),
    ("completed", "Пакет признаков готов", 100),
]


def run_dir(run_id: str) -> Path:
    return PIPELINE_DIR / run_id


def run_state_path(run_id: str) -> Path:
    return run_dir(run_id) / "run.json"


def save_run(run: dict[str, Any]) -> None:
    directory = run_dir(run["id"])
    directory.mkdir(parents=True, exist_ok=True)
    run_state_path(run["id"]).write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")


def load_run(run_id: str) -> dict[str, Any] | None:
    cached = RUNS.get(run_id)
    if cached is not None:
        return cached
    path = run_state_path(run_id)
    if not path.exists():
        return None
    run = json.loads(path.read_text(encoding="utf-8"))
    RUNS[run_id] = run
    return run


def progress_from_created_at(created_at: str) -> int:
    try:
        started = datetime.fromisoformat(created_at)
    except ValueError:
        return 100
    elapsed = max(0.0, (datetime.utcnow() - started).total_seconds())
    return min(100, int((elapsed / float(os.getenv("PARSER_RUN_SECONDS", "22"))) * 100))


def stage_for_progress(progress: int) -> dict[str, Any]:
    current = STAGES[0]
    for stage in STAGES:
        if progress >= stage[2]:
            current = stage
    return {"id": current[0], "title": current[1], "threshold": current[2]}


def module_statuses(progress: int) -> list[dict[str, Any]]:
    windows = {
        "sentinel_clouds": (18, 40),
        "landsat_qa": (22, 44),
        "era5_land": (40, 58),
        "dem_terrain": (55, 72),
        "icesat_atl08": (62, 82),
        "osm_population": (72, 88),
    }
    labels = {"waiting": "ожидает", "running": "подготовка слоя", "ready": "готово"}
    modules = []
    for module in DATA_MODULES:
        start, ready = windows[module["id"]]
        if progress >= ready:
            status = "ready"
        elif progress >= start:
            status = "running"
        else:
            status = "waiting"
        modules.append({**module, "status": status, "status_label": labels[status]})
    return modules


def logs_for_progress(progress: int) -> list[dict[str, str]]:
    logs = []
    for index, (_, title, threshold) in enumerate(STAGES):
        if threshold <= max(progress, 4):
            logs.append({"time": f"00:{index * 3 + 2:02d}", "message": title})
    return logs


def xy_to_lat_lng(x: float, y: float) -> tuple[float, float]:
    center_lat = 55.7572
    center_lng = 52.0703
    field_km = 15.0
    lat = center_lat + (y - 0.5) * field_km / 111.32
    lng = center_lng + (x - 0.5) * field_km / (111.32 * math.cos(math.radians(center_lat)))
    return lat, lng


def build_feature_row(ix: int, iy: int, grid_size: int) -> dict[str, Any]:
    x = (ix + 0.5) / grid_size
    y = (iy + 0.5) / grid_size
    city_x, city_y = 0.18, 0.24
    industrial_x, industrial_y = 0.83, 0.34
    forest_x, forest_y = 0.72, 0.82
    road_y = 0.72

    dist_city = math.hypot(x - city_x, y - city_y) * 15 + 0.08
    dist_industrial = math.hypot(x - industrial_x, y - industrial_y) * 15 + 0.08
    dist_road = abs(y - road_y) * 15 + 0.04

    river_y = 0.28 + 0.09 * math.sin(2 * math.pi * (x + 0.18))
    water_share = max(0.0, min(0.85, 0.72 * math.exp(-((abs(y - river_y) / 0.045) ** 2))))
    forest_dist2 = (x - forest_x) ** 2 + (y - forest_y) ** 2
    forest_share = max(0.0, min(0.9, 0.84 * math.exp(-forest_dist2 / (2 * 0.13**2))))
    urban_pressure = max(
        0.0,
        min(
            1.9,
            1.15 * math.exp(-(dist_city / 3.0) ** 2)
            + 1.45 * math.exp(-(dist_industrial / 2.4) ** 2)
            + 0.34 * math.exp(-(dist_road / 1.35) ** 2),
        ),
    )

    lat, lng = xy_to_lat_lng(x, y)
    ndvi = max(0.05, min(0.92, 0.68 - 0.18 * urban_pressure - 0.12 * water_share + 0.10 * forest_share))
    nbr = max(-0.2, min(0.85, 0.50 + 0.11 * forest_share - 0.12 * urban_pressure - 0.05 * water_share))
    soil_moisture = max(0.04, min(0.9, 0.42 + 0.24 * water_share - 0.06 * urban_pressure))
    land_surface_temp = max(0.0, min(1.0, 0.42 + 0.17 * urban_pressure - 0.07 * water_share - 0.06 * forest_share))
    slope = max(0.0, min(1.0, 0.10 + 0.26 * abs(x - 0.55) + 0.12 * abs(y - 0.45)))
    population_density = max(
        5,
        min(2100, 45 + 1180 * math.exp(-(dist_city / 3.1) ** 2) + 510 * math.exp(-(dist_industrial / 2.2) ** 2)),
    )

    return {
        "cell_id": f"cell_{ix:03d}_{iy:03d}",
        "grid_x": ix,
        "grid_y": iy,
        "lat": round(lat, 7),
        "lng": round(lng, 7),
        "x": round(x, 6),
        "y": round(y, 6),
        "ndvi": round(ndvi, 6),
        "nbr": round(nbr, 6),
        "soil_moisture": round(soil_moisture, 6),
        "land_surface_temp": round(land_surface_temp, 6),
        "slope": round(slope, 6),
        "urban_pressure": round(urban_pressure, 6),
        "water_share": round(water_share, 6),
        "forest_share": round(forest_share, 6),
        "dist_city_km": round(dist_city, 4),
        "dist_industrial_km": round(dist_industrial, 4),
        "dist_road_km": round(dist_road, 4),
        "population_density": round(population_density, 2),
    }


def write_context_layers(path: Path) -> None:
    features = [
        {
            "type": "Feature",
            "properties": {"name": "Бетьки", "layer": "settlement"},
            "geometry": {"type": "Point", "coordinates": [52.0703, 55.7572]},
        },
        {
            "type": "Feature",
            "properties": {"name": "промышленная зона", "layer": "industrial"},
            "geometry": {"type": "Point", "coordinates": [52.1630, 55.7355]},
        },
        {
            "type": "Feature",
            "properties": {"name": "лесной массив", "layer": "forest"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[52.105, 55.805], [52.192, 55.805], [52.192, 55.858], [52.105, 55.858], [52.105, 55.805]]],
            },
        },
        {
            "type": "Feature",
            "properties": {"name": "русло Камы", "layer": "water"},
            "geometry": {"type": "LineString", "coordinates": [[51.94, 55.715], [52.03, 55.735], [52.13, 55.725], [52.22, 55.755]]},
        },
    ]
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_run_artifacts(run: dict[str, Any]) -> dict[str, Any]:
    directory = run_dir(run["id"])
    directory.mkdir(parents=True, exist_ok=True)

    features_path = directory / "prepared_features.csv"
    context_path = directory / "context_layers.geojson"
    metadata_path = directory / "feature_metadata.json"

    if not features_path.exists():
        grid_size = int(os.getenv("PARSER_GRID_SIZE", "100"))
        with features_path.open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(build_feature_row(0, 0, grid_size).keys()))
            writer.writeheader()
            for ix in range(grid_size):
                for iy in range(grid_size):
                    writer.writerow(build_feature_row(ix, iy, grid_size))

    if not context_path.exists():
        write_context_layers(context_path)

    metadata = {
        "run_id": run["id"],
        "created_at": run["created_at"],
        "region": run["region"],
        "period_start": run["period_start"],
        "period_end": run["period_end"],
        "polygon_name": run["polygon_name"],
        "grid_size": int(os.getenv("PARSER_GRID_SIZE", "100")),
        "cell_size_m": 150,
        "feature_rows": sum(1 for _ in features_path.open("r", encoding="utf-8")) - 1,
        "schema": [
            "ndvi",
            "nbr",
            "soil_moisture",
            "land_surface_temp",
            "slope",
            "urban_pressure",
            "water_share",
            "forest_share",
            "dist_city_km",
            "dist_industrial_km",
            "population_density",
        ],
    }
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "directory": str(directory),
        "prepared_features": str(features_path),
        "context_layers": str(context_path),
        "feature_metadata": str(metadata_path),
        "relative_directory": f"pipeline_runs/{run['id']}",
    }


def build_manifest(run: dict[str, Any], progress: int) -> dict[str, Any]:
    modules = module_statuses(progress)
    artifacts = ensure_run_artifacts(run)
    return {
        "run_id": run["id"],
        "region": run["region"],
        "period": {"start": run["period_start"], "end": run["period_end"]},
        "polygon": {
            "name": run["polygon_name"],
            "crs": "EPSG:4326",
            "area_ha": 22500,
            "center": [55.7572, 52.0703],
        },
        "grid": {
            "cell_size_m": 150,
            "target_format": "tabular_feature_grid",
            "target_crs": "EPSG:4326",
            "rows": 10000,
        },
        "stage": stage_for_progress(progress),
        "progress": progress,
        "sources": modules,
        "quality": {
            "cloud_filtering": "Sentinel-2 + Landsat QA",
            "spatial_alignment": "target grid 150 m",
            "temporal_alignment": "daily to monthly aggregation",
            "crs": "EPSG:4326",
        },
        "parser_registry": registry_health(),
        "feature_artifact": artifacts["prepared_features"],
        "artifacts": [
            {"name": "prepared_features.csv", "kind": "feature_table", "path": artifacts["prepared_features"]},
            {"name": "context_layers.geojson", "kind": "context_geojson", "path": artifacts["context_layers"]},
            {"name": "feature_metadata.json", "kind": "metadata", "path": artifacts["feature_metadata"]},
        ],
        "logs": logs_for_progress(progress),
        "prepared_sources": sum(1 for module in modules if module["status"] == "ready"),
    }


def build_response(run: dict[str, Any]) -> dict[str, Any]:
    progress = progress_from_created_at(run["created_at"])
    status = "completed" if progress >= 100 else stage_for_progress(progress)["id"]
    completed_at = run.get("completed_at")
    if status == "completed" and not completed_at:
        completed_at = datetime.utcnow().isoformat(timespec="seconds")
        run["completed_at"] = completed_at
    manifest = build_manifest(run, progress)
    run["status"] = status
    run["manifest"] = manifest
    save_run(run)
    return {
        "id": run["id"],
        "region": run["region"],
        "period_start": run["period_start"],
        "period_end": run["period_end"],
        "polygon_name": run["polygon_name"],
        "created_at": run["created_at"],
        "completed_at": completed_at,
        "status": status,
        "progress": progress,
        "stage": manifest["stage"],
        "sources": manifest["sources"],
        "logs": manifest["logs"],
        "prepared_sources": manifest["prepared_sources"],
        "source_count": len(DATA_MODULES),
        "manifest": manifest,
    }


@app.get("/health")
def health():
    persisted_runs = len(list(PIPELINE_DIR.glob("*/run.json")))
    return jsonify(
        {
            "service": "agrocarbon-parsers",
            "status": "ok",
            "modules": len(DATA_MODULES),
            "parser_registry": registry_health(),
            "runs": persisted_runs,
            "data_dir": str(PIPELINE_DIR),
        }
    )


@app.post("/runs")
def start_run():
    payload = request.get_json(silent=True) or {}
    run_id = str(payload.get("run_id") or f"parser_{uuid.uuid4().hex[:12]}")
    run = {
        "id": run_id,
        "region": str(payload.get("region") or "Республика Татарстан"),
        "period_start": str(payload.get("period_start") or "2026-05-01"),
        "period_end": str(payload.get("period_end") or "2026-05-31"),
        "polygon_name": str(payload.get("polygon_name") or "Полигон около села Бетьки"),
        "created_at": str(payload.get("created_at") or datetime.utcnow().isoformat(timespec="seconds")),
        "completed_at": None,
        "status": "queued",
    }
    RUNS[run_id] = run
    save_run(run)
    return jsonify(build_response(run))


@app.get("/runs/<run_id>")
def get_run(run_id: str):
    run = load_run(run_id)
    if run is None:
        return jsonify({"error": "parser run not found"}), 404
    return jsonify(build_response(run))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PARSER_SERVICE_PORT", "8101")))
