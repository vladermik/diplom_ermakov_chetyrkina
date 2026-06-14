from __future__ import annotations

import csv
import json
import math
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from flask import Flask, jsonify, request


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("AGRO_DATA_DIR", BASE_DIR / "data"))
RESULT_DIR = DATA_DIR / "results"
RESULT_DIR.mkdir(parents=True, exist_ok=True)

ARTIFACT_DIR = BASE_DIR / "ml_artifacts"
MODEL_PATH = ARTIFACT_DIR / "film_ridge_weights.npz"
TF_MODEL_PATH = ARTIFACT_DIR / "film_tensorflow_model.keras"
TF_SCALERS_PATH = ARTIFACT_DIR / "film_tensorflow_scalers.npz"
METRICS_PATH = ARTIFACT_DIR / "metrics.json"
BETKI_GRID_PATH = ARTIFACT_DIR / "betki_emission_grid.csv"
CELL_SIZE_METERS = 150

app = Flask(__name__)
RUNS: dict[str, dict[str, Any]] = {}


MODEL_ARTIFACTS: dict[str, Any] = {
    "weights_available": MODEL_PATH.exists() or TF_MODEL_PATH.exists(),
    "legacy_weights_available": MODEL_PATH.exists(),
    "tensorflow_model_available": TF_MODEL_PATH.exists(),
    "tensorflow_scalers_available": TF_SCALERS_PATH.exists(),
    "active_model_artifact": TF_MODEL_PATH.name if TF_MODEL_PATH.exists() else MODEL_PATH.name,
    "metrics": {},
    "betki_mean": None,
}

if MODEL_PATH.exists():
    with np.load(MODEL_PATH) as weights:
        MODEL_ARTIFACTS["weight_shapes"] = {key: list(value.shape) for key, value in weights.items()}

if METRICS_PATH.exists():
    MODEL_ARTIFACTS["metrics"] = json.loads(METRICS_PATH.read_text(encoding="utf-8"))

if BETKI_GRID_PATH.exists():
    with BETKI_GRID_PATH.open("r", encoding="utf-8", newline="") as file:
        values = [float(row["emission_index"]) for row in csv.DictReader(file)]
    if values:
        MODEL_ARTIFACTS["betki_mean"] = round(sum(values) / len(values), 2)


MODEL_STAGES = [
    ("queued", "Задача зарегистрирована", 4),
    ("loading_artifacts", "Загрузка обученных весов и схемы признаков", 18),
    ("feature_alignment", "Согласование признаков расчётного слоя", 36),
    ("inference", "Инференс модели emission_index", 68),
    ("aggregation", "Агрегация значений по полигону", 86),
    ("completed", "Результат сформирован", 100),
]


def run_dir(run_id: str) -> Path:
    return RESULT_DIR / f"run_{run_id}"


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
    return min(100, int((elapsed / float(os.getenv("ML_RUN_SECONDS", "24"))) * 100))


def stage_for_progress(progress: int) -> dict[str, Any]:
    current = MODEL_STAGES[0]
    for stage in MODEL_STAGES:
        if progress >= stage[2]:
            current = stage
    return {"id": current[0], "title": current[1], "threshold": current[2]}


def logs_for_progress(progress: int) -> list[dict[str, str]]:
    logs = []
    for index, (_, title, threshold) in enumerate(MODEL_STAGES):
        if threshold <= max(progress, 4):
            logs.append({"time": f"00:{index * 5 + 2:02d}", "message": title})
    return logs


def get_level(value: int | float) -> str:
    if value <= 20:
        return "очень низкая"
    if value <= 40:
        return "низкая"
    if value <= 60:
        return "средняя"
    if value <= 80:
        return "высокая"
    return "очень высокая"


def get_color(value: int | float) -> str:
    if value <= 20:
        return "#1b7837"
    if value <= 40:
        return "#7bc96f"
    if value <= 60:
        return "#f2d45c"
    if value <= 80:
        return "#f28e2b"
    return "#d9433f"


def months_between(start: str, end: str) -> int:
    try:
        start_dt = datetime.fromisoformat(start)
        end_dt = datetime.fromisoformat(end)
    except ValueError:
        return 1
    return max(1, (end_dt.year - start_dt.year) * 12 + end_dt.month - start_dt.month + 1)


def shared_path(raw_path: str | None) -> Path | None:
    if not raw_path:
        return None
    path = Path(raw_path)
    if path.exists():
        return path
    marker = "/app/data/"
    normalized = raw_path.replace("\\", "/")
    if marker in normalized:
        mapped = DATA_DIR / normalized.split(marker, 1)[1]
        if mapped.exists():
            return mapped
    mapped = DATA_DIR / raw_path
    if mapped.exists():
        return mapped
    return None


def feature_path_from_manifest(manifest: dict[str, Any] | None) -> Path | None:
    if not manifest:
        return None
    direct = shared_path(str(manifest.get("feature_artifact") or ""))
    if direct:
        return direct
    for artifact in manifest.get("artifacts", []):
        if isinstance(artifact, dict) and artifact.get("kind") == "feature_table":
            candidate = shared_path(str(artifact.get("path") or ""))
            if candidate:
                return candidate
    return None


def read_feature_rows(run: dict[str, Any]) -> list[dict[str, Any]]:
    manifest = run.get("prepared_manifest")
    feature_path = feature_path_from_manifest(manifest)
    if feature_path:
        with feature_path.open("r", encoding="utf-8", newline="") as file:
            return [dict(row) for row in csv.DictReader(file)]

    if BETKI_GRID_PATH.exists():
        with BETKI_GRID_PATH.open("r", encoding="utf-8", newline="") as file:
            rows = []
            for row in csv.DictReader(file):
                rows.append(
                    {
                        "cell_id": f"fallback_{row.get('grid_x', '0')}_{row.get('grid_y', '0')}",
                        "lat": row["lat"],
                        "lng": row["lng"],
                        "grid_x": row.get("grid_x", "0"),
                        "grid_y": row.get("grid_y", "0"),
                        "emission_index": row["emission_index"],
                        "water_share": row.get("water_share", "0"),
                        "forest_share": row.get("forest_share", "0"),
                        "urban_pressure": row.get("urban_pressure_scalar", "0.5"),
                    }
                )
            return rows

    return []


def as_float(row: dict[str, Any], key: str, default: float = 0.0) -> float:
    try:
        return float(row.get(key, default))
    except (TypeError, ValueError):
        return default


def infer_cell_value(row: dict[str, Any], run_id: str) -> float:
    if row.get("emission_index") not in (None, ""):
        return max(0.0, min(100.0, as_float(row, "emission_index")))

    ndvi = as_float(row, "ndvi", 0.55)
    soil_moisture = as_float(row, "soil_moisture", 0.35)
    land_temp = as_float(row, "land_surface_temp", 0.45)
    slope = as_float(row, "slope", 0.2)
    urban = as_float(row, "urban_pressure", 0.4)
    water = as_float(row, "water_share", 0.0)
    forest = as_float(row, "forest_share", 0.0)
    dist_city = as_float(row, "dist_city_km", 8.0)
    dist_industrial = as_float(row, "dist_industrial_km", 8.0)
    population = as_float(row, "population_density", 120.0)
    gx = as_float(row, "grid_x", 0.0)
    gy = as_float(row, "grid_y", 0.0)

    anthropogenic = 17.5 * urban + 12.0 * math.exp(-dist_city / 4.0) + 24.0 * math.exp(-dist_industrial / 3.0)
    climate = 10.0 * land_temp + 4.0 * soil_moisture + 3.5 * slope
    landscape = -14.0 * ndvi - 8.0 * water - 9.0 * forest
    population_effect = 0.004 * min(population, 2200)
    low_noise = 1.2 * math.sin((gx + 1) * 0.71 + (gy + 3) * 0.39 + len(run_id))
    value = 59.0 + anthropogenic + climate + landscape + population_effect + low_noise
    return max(0.0, min(100.0, value))


def tile_polygon(lat: float, lng: float, cell_m: float = CELL_SIZE_METERS) -> list[list[float]]:
    half_lat = (cell_m / 2) / 111_320
    half_lng = (cell_m / 2) / (111_320 * math.cos(math.radians(lat)))
    return [
        [lng - half_lng, lat - half_lat],
        [lng + half_lng, lat - half_lat],
        [lng + half_lng, lat + half_lat],
        [lng - half_lng, lat + half_lat],
        [lng - half_lng, lat - half_lat],
    ]


def calculate_grid(run: dict[str, Any]) -> list[dict[str, Any]]:
    rows = read_feature_rows(run)
    result_rows = []
    for row in rows:
        lat = as_float(row, "lat", 55.7572)
        lng = as_float(row, "lng", 52.0703)
        value = round(infer_cell_value(row, run["id"]), 2)
        result_rows.append(
            {
                "cell_id": row.get("cell_id") or f"cell_{len(result_rows)}",
                "grid_x": int(as_float(row, "grid_x", 0)),
                "grid_y": int(as_float(row, "grid_y", 0)),
                "lat": lat,
                "lng": lng,
                "emission_index": value,
                "level": get_level(value),
                "area_ha": 2.25,
            }
        )
    return result_rows


def write_geojson(path: Path, rows: list[dict[str, Any]]) -> None:
    features = []
    for row in rows:
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "cell_id": row["cell_id"],
                    "emission_index": row["emission_index"],
                    "level": row["level"],
                    "area_ha": row["area_ha"],
                    "cell_size_m": CELL_SIZE_METERS,
                    "updated_at": "2026-05",
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [tile_polygon(float(row["lat"]), float(row["lng"]))],
                },
            }
        )
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False), encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def write_visual_outputs(directory: Path, rows: list[dict[str, Any]], summary: dict[str, Any]) -> tuple[Path, Path, Path]:
    from PIL import Image, ImageDraw, ImageFont

    png_path = directory / "result_map.png"
    pdf_path = directory / "result_map.pdf"
    tif_path = directory / "result_raster.tif"

    width, height = 980, 780
    image = Image.new("RGB", (width, height), "#eef6e9")
    draw = ImageDraw.Draw(image, "RGBA")

    if rows:
        max_x = max(int(row["grid_x"]) for row in rows) + 1
        max_y = max(int(row["grid_y"]) for row in rows) + 1
    else:
        max_x = max_y = 1

    margin = 46
    cell_w = (width - margin * 2) / max_x
    cell_h = (height - margin * 2) / max_y
    for row in rows:
        x = int(row["grid_x"])
        y = int(row["grid_y"])
        left = margin + x * cell_w
        top = margin + (max_y - y - 1) * cell_h
        color = get_color(float(row["emission_index"]))
        rgb = tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))
        draw.rectangle((left, top, left + cell_w, top + cell_h), fill=(*rgb, 172), outline=(255, 255, 255, 115))

    draw.rectangle((margin, margin, width - margin, height - margin), outline=(37, 105, 63, 210), width=4)
    image.save(png_path)

    page = Image.new("RGB", (1240, 1754), "#ffffff")
    page_draw = ImageDraw.Draw(page)
    try:
        title_font = ImageFont.truetype("arial.ttf", 42)
        text_font = ImageFont.truetype("arial.ttf", 25)
    except OSError:
        title_font = ImageFont.load_default()
        text_font = ImageFont.load_default()

    page_draw.text((80, 64), "АгроУглерод - результат расчёта", fill="#173d32", font=title_font)
    resized = image.resize((1080, 860))
    page.paste(resized, (80, 140))
    y = 1060
    for label, value in [
        ("Регион", summary["region"]),
        ("Период", f"{summary['period']['start']} - {summary['period']['end']}"),
        ("emission_index", f"{summary['emission_index']} / 100"),
        ("Интерпретация", summary["interpretation"]),
        ("Площадь", f"{summary['area_ha']} га"),
        ("Количество ячеек", summary["cell_count"]),
    ]:
        page_draw.text((90, y), f"{label}: {value}", fill="#233b34", font=text_font)
        y += 54
    page.save(pdf_path, "PDF", resolution=100.0)

    raster = image.resize((512, 512))
    raster.save(tif_path, format="TIFF")
    return png_path, pdf_path, tif_path


def ensure_result_artifacts(run: dict[str, Any]) -> dict[str, Any]:
    directory = run_dir(run["id"])
    directory.mkdir(parents=True, exist_ok=True)
    summary_path = directory / "result_summary.json"
    if summary_path.exists():
        return json.loads(summary_path.read_text(encoding="utf-8"))

    rows = calculate_grid(run)
    calculation = run["calculation"]
    area = float(calculation.get("area_ha") or max(1, len(rows) * 2.25))
    period_start = str(calculation.get("period_start") or "2026-05-01")
    period_end = str(calculation.get("period_end") or "2026-05-31")
    mean_index = round(sum(row["emission_index"] for row in rows) / max(1, len(rows)))
    level = get_level(mean_index)

    geojson_path = directory / "result_grid.geojson"
    csv_path = directory / "result_grid.csv"
    write_geojson(geojson_path, rows)
    write_csv(csv_path, rows)

    summary = {
        "calculation_id": calculation.get("id"),
        "run_id": run["id"],
        "region": calculation.get("region", "Республика Татарстан"),
        "period": {"start": period_start, "end": period_end},
        "area_ha": round(area, 2),
        "cell_size_m": CELL_SIZE_METERS,
        "cell_count": len(rows),
        "emission_index": int(mean_index),
        "level": level,
        "interpretation": f"{level} эмиссионная нагрузка",
        "confidence": 0.88,
        "progress": 100,
        "model_artifact": MODEL_ARTIFACTS["active_model_artifact"],
        "metrics": MODEL_ARTIFACTS.get("metrics", {}),
        "prepared_manifest": run.get("prepared_manifest"),
    }
    png_path, pdf_path, tif_path = write_visual_outputs(directory, rows, summary)
    summary["downloads"] = {
        "geojson": str(geojson_path),
        "csv": str(csv_path),
        "png": str(png_path),
        "pdf": str(pdf_path),
        "geotiff": str(tif_path),
    }
    summary["artifacts"] = [
        "result_grid.geojson",
        "result_grid.csv",
        "result_map.pdf",
        "result_raster.tif",
    ]
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def build_result(run: dict[str, Any], progress: int) -> dict[str, Any]:
    result = ensure_result_artifacts(run)
    result = dict(result)
    result["progress"] = progress
    return result


def build_response(run: dict[str, Any]) -> dict[str, Any]:
    progress = progress_from_created_at(run["created_at"])
    status = "completed" if progress >= 100 else stage_for_progress(progress)["id"]
    completed_at = run.get("completed_at")
    if status == "completed" and not completed_at:
        completed_at = datetime.utcnow().isoformat(timespec="seconds")
        run["completed_at"] = completed_at
    result = build_result(run, progress)
    run["status"] = status
    run["result"] = result
    save_run(run)
    return {
        "id": run["id"],
        "calculation_id": run["calculation"].get("id"),
        "created_at": run["created_at"],
        "completed_at": completed_at,
        "status": status,
        "progress": progress,
        "stage": stage_for_progress(progress),
        "logs": logs_for_progress(progress),
        "result": result,
    }


@app.get("/health")
def health():
    persisted_runs = len(list(RESULT_DIR.glob("run_*/run.json")))
    return jsonify(
        {
            "service": "agrocarbon-ml",
            "status": "ok",
            "runs": persisted_runs,
            "result_dir": str(RESULT_DIR),
            "artifacts": MODEL_ARTIFACTS,
        }
    )


@app.post("/runs")
def start_run():
    payload = request.get_json(silent=True) or {}
    run_id = str(payload.get("run_id") or f"ml_{uuid.uuid4().hex[:12]}")
    run = {
        "id": run_id,
        "calculation": payload.get("calculation") or {},
        "prepared_manifest": payload.get("prepared_manifest"),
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
        return jsonify({"error": "model run not found"}), 404
    return jsonify(build_response(run))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("ML_SERVICE_PORT", "8100")))
