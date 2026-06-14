from __future__ import annotations

import io
import json
import math
import os
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from flask import Flask, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
STATIC_IMG_DIR = BASE_DIR / "static" / "img"
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "agrocarbon.db"
GEOJSON_PATH = DATA_DIR / "mock_result.geojson"
PNG_PATH = DATA_DIR / "mock_result.png"
STATIC_PNG_PATH = STATIC_IMG_DIR / "mock_result.png"
PDF_PATH = DATA_DIR / "mock_result.pdf"
TIFF_PATH = DATA_DIR / "mock_result.tif"
DATA_COLLECTION_MANIFEST_PATH = DATA_DIR / "data_collection_manifest.json"
RESULTS_DIR = DATA_DIR / "results"
TILE_CACHE_DIR = DATA_DIR / "tile_cache"
PRICE_PER_HECTARE_MONTH = 5
RESULT_MAX_TILES = 4500
ML_SERVICE_URL = os.getenv("ML_SERVICE_URL", "").rstrip("/")
PARSER_SERVICE_URL = os.getenv("PARSER_SERVICE_URL", "").rstrip("/")
SERVICE_TIMEOUT_SECONDS = float(os.getenv("SERVICE_TIMEOUT_SECONDS", "2.5"))

TERRITORY_FORMAT_OPTIONS = [
    "GeoJSON",
    "KML",
    "Shapefile ZIP",
    "WKT",
    "GPX",
]

TERRITORY_FORMAT_EXTENSIONS = {
    "GeoJSON": {".geojson", ".json"},
    "KML": {".kml"},
    "Shapefile ZIP": {".zip"},
    "WKT": {".wkt", ".txt"},
    "GPX": {".gpx"},
}

REGION_CENTERS = {
    "Республика Татарстан": {"center": [55.7961, 49.1064], "zoom": 7},
    "Краснодарский край": {"center": [45.0355, 38.9753], "zoom": 7},
    "Ставропольский край": {"center": [45.0448, 41.9690], "zoom": 7},
    "Ростовская область": {"center": [47.2225, 39.7187], "zoom": 7},
    "Воронежская область": {"center": [51.6608, 39.2003], "zoom": 7},
    "Белгородская область": {"center": [50.5954, 36.5873], "zoom": 8},
    "Курская область": {"center": [51.7304, 36.1926], "zoom": 8},
    "Липецкая область": {"center": [52.6088, 39.5992], "zoom": 8},
    "Тамбовская область": {"center": [52.7212, 41.4523], "zoom": 8},
    "Орловская область": {"center": [52.9686, 36.0698], "zoom": 8},
    "Волгоградская область": {"center": [48.7080, 44.5133], "zoom": 7},
    "Саратовская область": {"center": [51.5336, 46.0343], "zoom": 7},
    "Самарская область": {"center": [53.1959, 50.1002], "zoom": 7},
    "Пензенская область": {"center": [53.1950, 45.0183], "zoom": 8},
    "Ульяновская область": {"center": [54.3142, 48.4031], "zoom": 8},
    "Оренбургская область": {"center": [51.7682, 55.0969], "zoom": 7},
    "Республика Башкортостан": {"center": [54.7348, 55.9579], "zoom": 7},
    "Чувашская Республика": {"center": [56.1439, 47.2489], "zoom": 8},
    "Республика Мордовия": {"center": [54.1874, 45.1839], "zoom": 8},
    "Республика Марий Эл": {"center": [56.6344, 47.8998], "zoom": 8},
    "Алтайский край": {"center": [53.3561, 83.7496], "zoom": 7},
    "Омская область": {"center": [54.9893, 73.3682], "zoom": 7},
    "Новосибирская область": {"center": [55.0302, 82.9204], "zoom": 7},
    "Другое": {"center": [55.7558, 37.6173], "zoom": 4},
}

REGION_OPTIONS = list(REGION_CENTERS.keys())

POLYGON_FORMAT_OPTIONS = [
    "GeoJSON",
    "KML",
    "Shapefile ZIP",
    "WKT",
    "Пока нет файла",
]

MOCK_POLYGON = [
    [55.7434, 52.0250],
    [55.7418, 52.2460],
    [55.7050, 52.2610],
    [55.6090, 52.2450],
    [55.6102, 52.0310],
    [55.6600, 52.0220],
]

CELL_SIZE_METERS = 150

DATA_SOURCE_MODULES = [
    {
        "id": "sentinel_clouds",
        "name": "Sentinel-2 Cloud Mask",
        "kind": "Спутниковые данные",
        "source": "Google Earth Engine / Sentinel-2",
        "resolution": "10-20 м",
        "time_step": "3-5 дней",
        "signals": ["cloud_probability", "cloudmask", "shadows"],
        "role": "фильтрация облачности и подготовка мультиспекральных снимков",
        "mode": "контур GEE API",
    },
    {
        "id": "landsat_clouds",
        "name": "Landsat 8 QA",
        "kind": "Спутниковые данные",
        "source": "Google Earth Engine / Landsat 8",
        "resolution": "30 м",
        "time_step": "3-5 дней",
        "signals": ["cloud_mask", "shadow_mask", "surface_reflectance"],
        "role": "резервный мультиспектральный слой и контроль облачности",
        "mode": "контур GEE API",
    },
    {
        "id": "era5_land",
        "name": "ERA5-Land",
        "kind": "Погодные данные",
        "source": "Copernicus Climate Data Store",
        "resolution": "0.1°",
        "time_step": "1 день",
        "signals": ["temperature", "precipitation", "ssrd", "lai"],
        "role": "погодные условия и биофизические факторы",
        "mode": "контур CDS API",
    },
    {
        "id": "dem_terrain",
        "name": "DEM Terrain",
        "kind": "Рельеф",
        "source": "GEE DEM / xdem",
        "resolution": "30 м",
        "time_step": "-",
        "signals": ["elevation", "slope", "aspect", "curvature"],
        "role": "признаки рельефа",
        "mode": "контур DEM API",
    },
    {
        "id": "icesat2_canopy",
        "name": "ICESat-2 ATL08",
        "kind": "Лесной покров",
        "source": "NASA Earthdata",
        "resolution": "~100 м вдоль трека",
        "time_step": "5-20 дней",
        "signals": ["canopy_height"],
        "role": "проверка высоты растительного покрова и лесных зон",
        "mode": "контур NASA API",
    },
    {
        "id": "osm_population",
        "name": "OSM + Population",
        "kind": "Жизнедеятельность человека",
        "source": "OpenStreetMap / Kontur Population",
        "resolution": "векторные объекты",
        "time_step": "3 часа",
        "signals": ["roads_distance", "settlements_distance", "industrial_distance", "population_density"],
        "role": "антропогенные признаки: города, дороги, промышленные зоны",
        "mode": "контур Overpass API",
    },
]

COLLECTION_STAGES = [
    ("queued", "Запрос принят", 4),
    ("validation", "Валидация полигона и периода", 12),
    ("catalog", "Формирование каталога сцен", 24),
    ("satellite", "Получение спутниковых слоёв", 40),
    ("climate", "Получение погодных рядов ERA5-Land", 54),
    ("terrain", "Подготовка рельефных признаков", 68),
    ("context", "Загрузка OSM и контекстных слоёв", 82),
    ("harmonization", "Согласование сетки и разрешения", 94),
    ("completed", "Входные данные подготовлены", 100),
]

MODEL_STAGES = [
    ("queued", "Расчёт поставлен в очередь", 4),
    ("features", "Подготовка признаков модели", 18),
    ("normalization", "Нормализация слоёв по сетке 150 м", 34),
    ("inference", "Расчёт emission_index по ячейкам", 54),
    ("aggregation", "Агрегация результата по территории", 74),
    ("exports", "Формирование карты и выгрузок", 92),
    ("completed", "Расчёт выполнен", 100),
]

COLLECTION_PROGRESS_TIMELINE = [
    (0.0, 0),
    (0.2, 4),
    (0.8, 12),
    (1.5, 24),
    (2.3, 40),
    (5.0, 54),
    (6.8, 68),
    (7.7, 82),
    (9.4, 94),
    (10.0, 100),
]

MODEL_PROGRESS_TIMELINE = [
    (0.0, 0),
    (0.25, 4),
    (1.0, 18),
    (2.4, 34),
    (3.2, 54),
    (6.9, 74),
    (7.8, 92),
    (10.0, 100),
]


def point_in_polygon(point: list[float], polygon: list[list[float]]) -> bool:
    lat, lng = point
    inside = False
    previous = polygon[-1]
    for current in polygon:
        lat_i, lng_i = current
        lat_j, lng_j = previous
        crosses = (lat_i > lat) != (lat_j > lat)
        if crosses:
            lng_on_edge = (lng_j - lng_i) * (lat - lat_i) / (lat_j - lat_i) + lng_i
            if lng < lng_on_edge:
                inside = not inside
        previous = current
    return inside


def ccw(a: list[float], b: list[float], c: list[float]) -> bool:
    return (c[0] - a[0]) * (b[1] - a[1]) > (b[0] - a[0]) * (c[1] - a[1])


def segments_intersect(a: list[float], b: list[float], c: list[float], d: list[float]) -> bool:
    return ccw(a, c, d) != ccw(b, c, d) and ccw(a, b, c) != ccw(a, b, d)


def point_in_bbox(point: list[float], south: float, west: float, north: float, east: float) -> bool:
    lat, lng = point
    return south <= lat <= north and west <= lng <= east


def cell_intersects_polygon(south: float, west: float, north: float, east: float, polygon: list[list[float]]) -> bool:
    corners = [
        [south, west],
        [south, east],
        [north, east],
        [north, west],
    ]
    if any(point_in_polygon(corner, polygon) for corner in corners):
        return True
    if any(point_in_bbox(point, south, west, north, east) for point in polygon):
        return True

    cell_edges = list(zip(corners, corners[1:] + corners[:1]))
    polygon_edges = list(zip(polygon, polygon[1:] + polygon[:1]))
    return any(segments_intersect(a, b, c, d) for a, b in cell_edges for c, d in polygon_edges)


def deterministic_noise(row: int, col: int, base_value: float) -> float:
    raw = math.sin(row * 12.9898 + col * 78.233) * 43758.5453
    fine_noise = (raw - math.floor(raw)) * 2 - 1
    smooth_noise = 0.62 * math.sin(row * 0.34 + col * 0.23) + 0.28 * math.cos(row * 0.18 - col * 0.29) + 0.10 * fine_noise
    return base_value * 0.15 * max(-1, min(1, smooth_noise))


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    mean_lat = math.radians((lat1 + lat2) / 2)
    d_lat = (lat1 - lat2) * 111.32
    d_lng = (lng1 - lng2) * 111.32 * math.cos(mean_lat)
    return math.sqrt(d_lat * d_lat + d_lng * d_lng)


def gaussian_hotspot(lat: float, lng: float, hotspot: dict[str, float]) -> float:
    distance = distance_km(lat, lng, hotspot["lat"], hotspot["lng"])
    return hotspot["weight"] * math.exp(-(distance * distance) / (2 * hotspot["radius_km"] * hotspot["radius_km"]))


def distance_to_segment_km(lat: float, lng: float, start: dict[str, float], end: dict[str, float]) -> float:
    mean_lat = math.radians((lat + start["lat"] + end["lat"]) / 3)
    x = lng * 111.32 * math.cos(mean_lat)
    y = lat * 111.32
    x1 = start["lng"] * 111.32 * math.cos(mean_lat)
    y1 = start["lat"] * 111.32
    x2 = end["lng"] * 111.32 * math.cos(mean_lat)
    y2 = end["lat"] * 111.32
    dx = x2 - x1
    dy = y2 - y1
    length_squared = dx * dx + dy * dy
    t = 0 if length_squared == 0 else max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / length_squared))
    projection_x = x1 + t * dx
    projection_y = y1 + t * dy
    return math.sqrt((x - projection_x) ** 2 + (y - projection_y) ** 2)


def gaussian_corridor(lat: float, lng: float, corridor: dict[str, Any]) -> float:
    distance = distance_to_segment_km(lat, lng, corridor["start"], corridor["end"])
    return corridor["weight"] * math.exp(-(distance * distance) / (2 * corridor["radius_km"] * corridor["radius_km"]))


def industrial_context_score(lat: float, lng: float) -> float:
    positive_hotspots = [
        {"lat": 55.705, "lng": 52.345, "radius_km": 8.5, "weight": 46},  # Набережные Челны
        {"lat": 55.690, "lng": 52.270, "radius_km": 3.4, "weight": 30},  # восточная городская кромка
        {"lat": 55.600, "lng": 52.005, "radius_km": 6.4, "weight": 54},  # Нижнекамскнефтехим
        {"lat": 55.640, "lng": 52.040, "radius_km": 4.2, "weight": 24},  # Нижнекамский промышленный пояс
        {"lat": 55.755, "lng": 52.060, "radius_km": 4.8, "weight": 46},  # Елабуга и Алабуга
        {"lat": 55.742, "lng": 52.150, "radius_km": 3.6, "weight": 15},  # северные промышленные площадки
        {"lat": 55.625, "lng": 52.220, "radius_km": 3.2, "weight": 13},  # юго-восточная сухопутная зона
    ]
    road_corridors = [
        {
            "start": {"lat": 55.742, "lng": 52.020},
            "end": {"lat": 55.736, "lng": 52.245},
            "radius_km": 0.9,
            "weight": 5,
        },
        {
            "start": {"lat": 55.615, "lng": 52.030},
            "end": {"lat": 55.705, "lng": 52.260},
            "radius_km": 1.0,
            "weight": 4,
        },
        {
            "start": {"lat": 55.650, "lng": 52.020},
            "end": {"lat": 55.625, "lng": 52.245},
            "radius_km": 0.85,
            "weight": 3,
        },
        {
            "start": {"lat": 55.735, "lng": 52.245},
            "end": {"lat": 55.610, "lng": 52.255},
            "radius_km": 1.0,
            "weight": 3,
        },
    ]
    cooling_hotspots = [
        {"lat": 55.735, "lng": 52.205, "radius_km": 4.8, "weight": 18},  # лесной массив севернее полигона
        {"lat": 55.720, "lng": 52.225, "radius_km": 3.0, "weight": 10},  # восточная кромка лесного массива
    ]
    water_corridors = [
        {
            "start": {"lat": 55.725, "lng": 52.020},
            "end": {"lat": 55.704, "lng": 52.036},
            "radius_km": 1.2,
            "weight": 10,
        },
        {
            "start": {"lat": 55.704, "lng": 52.036},
            "end": {"lat": 55.682, "lng": 52.050},
            "radius_km": 1.3,
            "weight": 11,
        },
        {
            "start": {"lat": 55.682, "lng": 52.050},
            "end": {"lat": 55.660, "lng": 52.066},
            "radius_km": 1.3,
            "weight": 11,
        },
        {
            "start": {"lat": 55.660, "lng": 52.066},
            "end": {"lat": 55.632, "lng": 52.035},
            "radius_km": 1.2,
            "weight": 9,
        },
        {
            "start": {"lat": 55.744, "lng": 52.240},
            "end": {"lat": 55.700, "lng": 52.255},
            "radius_km": 1.4,
            "weight": 8,
        },
        {
            "start": {"lat": 55.710, "lng": 52.095},
            "end": {"lat": 55.718, "lng": 52.170},
            "radius_km": 1.1,
            "weight": 4,
        },
    ]

    positive = sum(gaussian_hotspot(lat, lng, hotspot) for hotspot in positive_hotspots)
    roads = sum(gaussian_corridor(lat, lng, corridor) for corridor in road_corridors)
    cooling = sum(gaussian_hotspot(lat, lng, hotspot) for hotspot in cooling_hotspots)
    water = sum(gaussian_corridor(lat, lng, corridor) for corridor in water_corridors)
    local_texture = 0.45 * math.sin(lat * 95 + lng * 31) + 0.35 * math.cos(lat * 41 - lng * 78)
    return positive + roads - cooling - water + local_texture


def build_intersecting_mock_tiles() -> list[dict[str, Any]]:
    min_lat = min(point[0] for point in MOCK_POLYGON)
    max_lat = max(point[0] for point in MOCK_POLYGON)
    min_lng = min(point[1] for point in MOCK_POLYGON)
    max_lng = max(point[1] for point in MOCK_POLYGON)
    center_lat = (min_lat + max_lat) / 2
    lat_step = CELL_SIZE_METERS / 111_320
    lng_step = CELL_SIZE_METERS / (111_320 * math.cos(math.radians(center_lat)))

    tiles: list[dict[str, Any]] = []
    row = 0
    south = min_lat
    while south < max_lat:
        col = 0
        west = min_lng
        while west < max_lng:
            north = south + lat_step
            east = west + lng_step
            if cell_intersects_polygon(south, west, north, east, MOCK_POLYGON):
                center_lng = west + lng_step / 2
                center_lat_cell = south + lat_step / 2
                east_ratio = (center_lng - min_lng) / (max_lng - min_lng)
                south_ratio = (max_lat - center_lat_cell) / (max_lat - min_lat)
                background = 12 + east_ratio * 4 + south_ratio * 2
                base_value = background + industrial_context_score(center_lat_cell, center_lng) - 10
                value = round(
                    max(
                        0,
                        min(
                            100,
                            base_value + deterministic_noise(row, col, base_value),
                        ),
                    )
                )
                tiles.append(
                    {
                        "id": f"T-{len(tiles) + 1:02d}",
                        "bounds": [[south, west], [north, east]],
                        "emission_index": value,
                    }
                )
            west += lng_step
            col += 1
        south += lat_step
        row += 1
    return tiles


MOCK_TILES = build_intersecting_mock_tiles()


app = Flask(__name__)
app.secret_key = os.environ.get("AGROCARBON_SECRET_KEY", "dev-agrocarbon-change-me")
app.config.update(
    MAX_CONTENT_LENGTH=16 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)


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


def get_color_by_emission_index(value: int | float) -> str:
    if value <= 20:
        return "#1b7837"
    if value <= 40:
        return "#7bc96f"
    if value <= 60:
        return "#f2d45c"
    if value <= 80:
        return "#f28e2b"
    return "#d9433f"


def init_storage() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATIC_IMG_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    TILE_CACHE_DIR.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(DB_PATH) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT NOT NULL,
                region TEXT NOT NULL,
                area_ha REAL NOT NULL,
                polygon_format TEXT NOT NULL,
                comment TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS calculations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                region TEXT NOT NULL,
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                area_ha REAL NOT NULL,
                billing_months INTEGER NOT NULL,
                price_rub REAL NOT NULL,
                territory_source TEXT NOT NULL,
                polygon_format TEXT NOT NULL,
                polygon_geojson TEXT,
                uploaded_filename TEXT,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS model_runs (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                calculation_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                result_json TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id),
                FOREIGN KEY (calculation_id) REFERENCES calculations(id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS data_collection_runs (
                id TEXT PRIMARY KEY,
                user_id INTEGER,
                region TEXT NOT NULL,
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                polygon_name TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                manifest_json TEXT NOT NULL
            )
            """
        )
        data_collection_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(data_collection_runs)").fetchall()
        }
        if "user_id" not in data_collection_columns:
            connection.execute("ALTER TABLE data_collection_runs ADD COLUMN user_id INTEGER")

    ensure_mock_files()


def tile_to_polygon(bounds: list[list[float]]) -> list[list[float]]:
    south_west, north_east = bounds
    south, west = south_west
    north, east = north_east
    return [
        [west, south],
        [east, south],
        [east, north],
        [west, north],
        [west, south],
    ]


def build_mock_geojson() -> dict[str, Any]:
    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "properties": {
                "feature_type": "polygon",
                "region": "Республика Татарстан",
                "period": "01.05.2026 - 31.05.2026",
                "emission_index": 73,
                "area_ha": 22500,
            },
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[lng, lat] for lat, lng in MOCK_POLYGON] + [[MOCK_POLYGON[0][1], MOCK_POLYGON[0][0]]]],
            },
        }
    ]

    for tile in MOCK_TILES:
        value = tile["emission_index"]
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "feature_type": "tile",
                    "tile_id": tile["id"],
                    "emission_index": value,
                    "level": get_level(value),
                    "area_ha": 2.25,
                    "updated_at": "май 2026",
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [tile_to_polygon(tile["bounds"])],
                },
            }
        )

    return {
        "type": "FeatureCollection",
        "name": "agrocarbon_result",
        "features": features,
    }


def ensure_mock_files() -> None:
    GEOJSON_PATH.write_text(
        json.dumps(build_mock_geojson(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    DATA_COLLECTION_MANIFEST_PATH.write_text(
        json.dumps(
            build_collection_manifest(
                run_id="preview",
                progress=100,
                region="Республика Татарстан",
                period_start="2026-05-01",
                period_end="2026-05-31",
                polygon_name="Полигон около села Бетьки",
            ),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    create_mock_png(PNG_PATH)
    create_mock_png(STATIC_PNG_PATH)
    create_result_pdf(PDF_PATH)

    if not TIFF_PATH.exists():
        create_mock_tiff(TIFF_PATH)


def create_mock_png(path: Path) -> None:
    try:
        from PIL import Image, ImageDraw, ImageFont

        def load_font(size: int):
            font_candidates = [
                "C:/Windows/Fonts/arial.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
                "arial.ttf",
            ]
            for font_path in font_candidates:
                try:
                    return ImageFont.truetype(font_path, size=size), True
                except OSError:
                    continue
            return ImageFont.load_default(), False

        width, height = 1200, 760
        map_left, map_top, map_right, map_bottom = 18, 18, 1182, 742
        image = Image.new("RGBA", (width, height), "#ffffff")
        map_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(map_layer)
        label_font, use_russian_labels = load_font(17)
        small_font, _ = load_font(13)
        control_font, _ = load_font(24)

        draw.rounded_rectangle((map_left, map_top, map_right, map_bottom), radius=24, fill="#eef2e6", outline="#d2ddd2")

        # OSM-like contextual base layer for static exports.
        draw.polygon(
            [(map_left, 250), (map_left + 70, 120), (map_left + 130, 338), (map_left + 92, map_bottom), (map_left, map_bottom)],
            fill="#c8e4b5",
        )
        draw.polygon(
            [(map_right - 182, map_top), (map_right, map_top), (map_right, 370), (map_right - 86, 465), (map_right - 160, 320)],
            fill="#b5d6a7",
        )
        draw.polygon(
            [(map_left, 312), (map_left + 70, 286), (map_left + 92, 352), (map_left + 24, 460), (map_left, 508)],
            fill="#b6dce9",
        )
        draw.polygon(
            [(map_right - 88, 255), (map_right, 214), (map_right, 530), (map_right - 118, 494), (map_right - 90, 365)],
            fill="#a9d7e8",
        )
        draw.polygon(
            [(map_left + 560, map_top), (map_left + 760, map_top), (map_left + 730, 155), (map_left + 605, 140)],
            fill="#b7d9a6",
        )
        draw.polygon(
            [(map_left + 845, 610), (map_left + 1030, 590), (map_left + 1045, map_bottom), (map_left + 822, map_bottom)],
            fill="#c6dfa8",
        )

        for offset in range(-120, map_right - map_left + 140, 118):
            x = map_left + offset
            draw.line((x, map_top, x - 115, map_bottom), fill="#cad8c9", width=2)
        for offset in range(0, map_bottom - map_top, 86):
            y = map_top + offset
            draw.line((map_left, y, map_right, y + 42), fill="#d2ded0", width=2)

        roads = [
            ((map_left + 72, 46), (map_right - 160, 715), 16, "#fff4cf", "#cfa859"),
            ((map_left + 255, map_top + 12), (map_right - 90, 498), 13, "#fff7d7", "#d6b968"),
            ((map_left + 95, map_bottom - 78), (map_right - 75, 590), 12, "#ffffff", "#d8c68a"),
            ((map_right - 140, map_top), (map_right - 90, map_bottom), 14, "#f6f1df", "#b7a978"),
        ]
        for start, end, width_px, fill, outline in roads:
            draw.line((*start, *end), fill=fill, width=width_px)
            draw.line((*start, *end), fill=outline, width=2)

        labels = [
            ("Мальцево", map_left + 705, map_top + 6),
            ("Красный Ключ", map_left + 705, map_bottom - 114),
            ("Сидоровка", map_right - 95, map_bottom - 275),
            ("Энергоремонт", map_right - 100, map_top + 330),
            ("Костенеево", map_left + 680, map_bottom - 70),
        ]
        for label, x, y in labels:
            draw.text((x + 1, y + 1), label, fill="#ffffff", font=label_font)
            draw.text((x, y), label, fill="#65706a", font=label_font)

        lat_values = [point[0] for point in MOCK_POLYGON]
        lng_values = [point[1] for point in MOCK_POLYGON]
        for tile in MOCK_TILES:
            lat_values.extend([tile["bounds"][0][0], tile["bounds"][1][0]])
            lng_values.extend([tile["bounds"][0][1], tile["bounds"][1][1]])

        min_lat, max_lat = min(lat_values), max(lat_values)
        min_lng, max_lng = min(lng_values), max(lng_values)
        lat_pad = (max_lat - min_lat) * 0.065
        lng_pad = (max_lng - min_lng) * 0.105
        min_lat -= lat_pad
        max_lat += lat_pad
        min_lng -= lng_pad
        max_lng += lng_pad

        def project(point: list[float]) -> tuple[float, float]:
            lat, lng = point
            x = map_left + (lng - min_lng) / (max_lng - min_lng) * (map_right - map_left)
            y = map_bottom - (lat - min_lat) / (max_lat - min_lat) * (map_bottom - map_top)
            return x, y

        polygon_pixels = [project(point) for point in MOCK_POLYGON]
        draw.polygon(polygon_pixels, fill=(47, 125, 70, 22))
        draw.line(polygon_pixels + [polygon_pixels[0]], fill="#1f5f38", width=4)

        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        overlay_draw = ImageDraw.Draw(overlay)
        for tile in MOCK_TILES:
            value = tile["emission_index"]
            color = get_color_by_emission_index(value)
            rgb = tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))
            south_west, north_east = tile["bounds"]
            x1, y1 = project([north_east[0], south_west[1]])
            x2, y2 = project([south_west[0], north_east[1]])
            overlay_draw.rectangle((x1, y1, x2, y2), fill=(*rgb, 134), outline=(255, 255, 255, 205), width=1)
        map_layer = Image.alpha_composite(map_layer, overlay)
        draw = ImageDraw.Draw(map_layer)
        draw.line(polygon_pixels + [polygon_pixels[0]], fill="#1f5f38", width=4)

        legend_items = (
            [
                ("очень низкая", "#1b7837"),
                ("низкая", "#7bc96f"),
                ("средняя", "#f2d45c"),
                ("высокая", "#f28e2b"),
                ("очень высокая", "#d9433f"),
            ]
            if use_russian_labels
            else [
                ("very low", "#1b7837"),
                ("low", "#7bc96f"),
                ("medium", "#f2d45c"),
                ("high", "#f28e2b"),
                ("very high", "#d9433f"),
            ]
        )
        legend_x, legend_y = map_left + 20, map_bottom - 96
        draw.rounded_rectangle((legend_x, legend_y, legend_x + 385, legend_y + 74), radius=16, fill=(255, 255, 255, 226), outline="#d8e1dc")
        for idx, (label, color) in enumerate(legend_items):
            col = idx % 2
            row = idx // 2
            x = legend_x + 16 + col * 178
            y = legend_y + 13 + row * 22
            draw.rounded_rectangle((x, y + 1, x + 18, y + 17), radius=5, fill=color)
            draw.text((x + 27, y - 1), label, fill="#52615b", font=small_font)

        control_x, control_y = map_left + 22, map_top + 22
        draw.rounded_rectangle((control_x, control_y, control_x + 52, control_y + 104), radius=15, fill="#ffffff", outline="#d8e1dc")
        draw.line((control_x, control_y + 52, control_x + 52, control_y + 52), fill="#e3ebe6", width=1)
        draw.text((control_x + 19, control_y + 9), "+", fill="#16362f", font=control_font)
        draw.text((control_x + 22, control_y + 61), "-", fill="#16362f", font=control_font)

        attribution = "© OpenStreetMap contributors"
        bbox = draw.textbbox((0, 0), attribution, font=small_font)
        attr_w = bbox[2] - bbox[0] + 18
        attr_h = bbox[3] - bbox[1] + 10
        attr_x = map_right - attr_w - 12
        attr_y = map_bottom - attr_h - 10
        draw.rectangle((attr_x, attr_y, attr_x + attr_w, attr_y + attr_h), fill=(255, 255, 255, 226))
        draw.text((attr_x + 9, attr_y + 4), attribution, fill="#52615b", font=small_font)

        mask = Image.new("L", (width, height), 0)
        mask_draw = ImageDraw.Draw(mask)
        mask_draw.rounded_rectangle((map_left, map_top, map_right, map_bottom), radius=24, fill=255)
        image = Image.composite(map_layer, image, mask)
        image.convert("RGB").save(path, format="PNG")
    except Exception:
        # Tiny valid PNG fallback, used only if Pillow is unavailable in a local environment.
        import base64

        path.write_bytes(
            base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lC4svwAAAABJRU5ErkJggg=="
            )
        )


def create_result_pdf(path: Path) -> None:
    try:
        from PIL import Image, ImageDraw, ImageFont

        def load_font(size: int, bold: bool = False):
            font_candidates = [
                "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
                if bold
                else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
                "arialbd.ttf" if bold else "arial.ttf",
            ]
            for font_path in font_candidates:
                try:
                    return ImageFont.truetype(font_path, size=size), True
                except OSError:
                    continue
            return ImageFont.load_default(), False

        page_width, page_height = 1240, 1754
        margin = 70
        page = Image.new("RGB", (page_width, page_height), "#f4f7f1")
        draw = ImageDraw.Draw(page)

        title_font, use_russian_labels = load_font(36, bold=True)
        subtitle_font, _ = load_font(22)
        section_font, _ = load_font(28, bold=True)
        label_font, _ = load_font(17)
        value_font, _ = load_font(20, bold=True)
        small_font, _ = load_font(15)

        if use_russian_labels:
            title = "АгроУглерод"
            subtitle = "Отчёт по результату расчёта emission_index"
            map_caption = "Карта расчётного слоя"
            panel_title = "Панель результата"
            cards = [
                ("Регион", "Республика Татарстан"),
                ("Период", "01.05.2026 - 31.05.2026"),
                ("emission_index", "73 / 100"),
                ("Интерпретация", "высокая эмиссионная нагрузка"),
                ("Площадь полигона", "22 500 га"),
                ("Размер ячейки", "150 м"),
                ("Количество ячеек", f"{len(MOCK_TILES)}"),
            ]
            footer = "GeoJSON, PDF и GeoTIFF доступны для передачи в ГИС и внутреннюю отчётность."
        else:
            title = "AgroCarbon"
            subtitle = "emission_index calculation report"
            map_caption = "Calculation layer map"
            panel_title = "Result panel"
            cards = [
                ("Region", "Republic of Tatarstan"),
                ("Period", "01.05.2026 - 31.05.2026"),
                ("emission_index", "73 / 100"),
                ("Interpretation", "high emission load"),
                ("Polygon area", "22 500 ha"),
                ("Cell size", "150 m"),
                ("Cell count", f"{len(MOCK_TILES)}"),
            ]
            footer = "GeoJSON, PDF and GeoTIFF are available for GIS workflows and internal reporting."

        draw.rectangle((0, 0, page_width, 126), fill="#16362f")
        draw.text((margin, 34), title, fill="#ffffff", font=title_font)
        draw.text((margin, 82), subtitle, fill="#cfe6d4", font=subtitle_font)

        if not PNG_PATH.exists():
            create_mock_png(PNG_PATH)

        source_map = Image.open(PNG_PATH).convert("RGB")
        source_map.thumbnail((page_width - margin * 2, 720), Image.Resampling.LANCZOS)
        map_x = margin + ((page_width - margin * 2) - source_map.width) // 2
        map_y = 172
        draw.text((margin, 142), map_caption, fill="#16362f", font=label_font)
        draw.rounded_rectangle(
            (margin - 1, map_y - 1, page_width - margin + 1, map_y + source_map.height + 1),
            radius=24,
            fill="#ffffff",
            outline="#d8e1dc",
        )
        page.paste(source_map, (map_x, map_y))

        panel_y = map_y + source_map.height + 54
        panel_x = margin
        panel_w = page_width - margin * 2
        panel_h = 430
        draw.rounded_rectangle(
            (panel_x, panel_y, panel_x + panel_w, panel_y + panel_h),
            radius=24,
            fill="#ffffff",
            outline="#d8e1dc",
        )
        draw.text((panel_x + 30, panel_y + 28), panel_title, fill="#16362f", font=section_font)

        card_gap = 18
        card_w = (panel_w - 60 - card_gap) // 2
        card_h = 74
        start_x = panel_x + 30
        start_y = panel_y + 88
        for index, (label, value) in enumerate(cards):
            col = index % 2
            row = index // 2
            x = start_x + col * (card_w + card_gap)
            y = start_y + row * (card_h + 14)
            draw.rounded_rectangle((x, y, x + card_w, y + card_h), radius=16, fill="#f8fbf7", outline="#e0e8e3")
            draw.text((x + 18, y + 13), label, fill="#52615b", font=label_font)
            value_fill = "#d9534f" if label == "emission_index" else "#16362f"
            draw.text((x + 18, y + 39), value, fill=value_fill, font=value_font)

        draw.text((panel_x + 30, panel_y + panel_h - 44), footer, fill="#52615b", font=small_font)
        page.save(path, "PDF", resolution=150.0)
    except Exception:
        path.write_bytes(
            b"%PDF-1.4\n"
            b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R>>endobj\n"
            b"4 0 obj<</Length 72>>stream\n"
            b"BT /F1 18 Tf 72 760 Td (AgroCarbon calculation report) Tj ET\n"
            b"endstream endobj\n"
            b"xref\n0 5\n0000000000 65535 f \n"
            b"trailer<</Root 1 0 R/Size 5>>\nstartxref\n252\n%%EOF\n"
        )


def create_mock_tiff(path: Path) -> None:
    try:
        from PIL import Image, ImageDraw

        image = Image.new("RGB", (360, 240), "#f4f7f1")
        draw = ImageDraw.Draw(image)
        draw.rectangle((24, 24, 336, 216), outline="#2f7d46", width=4)
        draw.text((48, 52), "AgroCarbon result", fill="#16362f")
        draw.text((48, 84), "GeoTIFF export", fill="#52615b")
        image.save(path, format="TIFF")
    except Exception:
        path.write_bytes(b"II*\x00\x08\x00\x00\x00\x00\x00\x00\x00GeoTIFF export for AgroCarbon")


def csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


app.jinja_env.globals["csrf_token"] = csrf_token


def validate_csrf_token() -> bool:
    form_token = request.form.get("_csrf_token", "")
    session_token = session.get("_csrf_token", "")
    return bool(form_token and session_token and secrets.compare_digest(form_token, session_token))


def request_json_service(method: str, url: str, payload: dict[str, Any] | None = None) -> dict[str, Any] | None:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request_obj = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request_obj, timeout=SERVICE_TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        print(f"External service call failed: {url}: {exc}")
        return None


def parse_json_object(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def resolve_data_path(raw_path: str | None) -> Path | None:
    if not raw_path:
        return None
    path = Path(raw_path)
    if path.exists():
        return path

    normalized = raw_path.replace("\\", "/")
    marker = "/app/data/"
    if marker in normalized:
        mapped = DATA_DIR / normalized.split(marker, 1)[1]
        if mapped.exists():
            return mapped

    mapped = DATA_DIR / normalized.lstrip("/")
    if mapped.exists():
        return mapped
    return None


def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT id, name, email, created_at
            FROM users
            WHERE id = ?
            """,
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def get_user_by_email(email: str) -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT id, name, email, password_hash, created_at
            FROM users
            WHERE lower(email) = lower(?)
            """,
            (email,),
        ).fetchone()
    return dict(row) if row else None


def get_current_user() -> dict[str, Any] | None:
    user_id = session.get("user_id")
    if not user_id:
        return None
    try:
        return get_user_by_id(int(user_id))
    except (TypeError, ValueError):
        session.pop("user_id", None)
        return None


@app.context_processor
def inject_current_user() -> dict[str, Any]:
    return {"current_user": get_current_user()}


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if get_current_user() is None:
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)

    return wrapped_view


def create_user(name: str, email: str, password: str) -> int:
    with sqlite3.connect(DB_PATH) as connection:
        cursor = connection.execute(
            """
            INSERT INTO users (name, email, password_hash, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (
                name,
                email.lower(),
                generate_password_hash(password),
                datetime.utcnow().isoformat(timespec="seconds"),
            ),
        )
        return int(cursor.lastrowid)


def parse_date(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d")


def calculate_billing_months(period_start: str, period_end: str) -> int:
    start = parse_date(period_start)
    end = parse_date(period_end)
    if end < start:
        raise ValueError("end_before_start")
    return max(1, (end.year - start.year) * 12 + end.month - start.month + 1)


def calculate_price(area_ha: float, billing_months: int) -> float:
    return round(area_ha * billing_months * PRICE_PER_HECTARE_MONTH, 2)


def normalize_calculation_price(calculation: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(calculation)
    normalized["price_rub"] = calculate_price(float(normalized["area_ha"]), int(normalized["billing_months"]))
    return normalized


def build_square_polygon_geojson(region: str, area_ha: float) -> str:
    region_view = REGION_CENTERS.get(region, REGION_CENTERS["Другое"])
    center_lat, center_lng = region_view["center"]
    side_m = math.sqrt(max(area_ha, 1.0) * 10000)
    half_lat = (side_m / 2) / 111320
    half_lng = (side_m / 2) / (111320 * math.cos(math.radians(center_lat)))
    coordinates = [
        [round(center_lng - half_lng, 7), round(center_lat - half_lat, 7)],
        [round(center_lng + half_lng, 7), round(center_lat - half_lat, 7)],
        [round(center_lng + half_lng, 7), round(center_lat + half_lat, 7)],
        [round(center_lng - half_lng, 7), round(center_lat + half_lat, 7)],
        [round(center_lng - half_lng, 7), round(center_lat - half_lat, 7)],
    ]
    return json.dumps(
        {
            "type": "Feature",
            "properties": {
                "source": "region_fallback",
                "region": region,
            },
            "geometry": {
                "type": "Polygon",
                "coordinates": [coordinates],
            },
        },
        ensure_ascii=False,
    )


def allowed_territory_file(filename: str, polygon_format: str) -> bool:
    suffix = Path(filename).suffix.lower()
    allowed_extensions = {ext.lower() for ext in TERRITORY_FORMAT_EXTENSIONS.get(polygon_format, set())}
    return bool(suffix and suffix in allowed_extensions)


def save_territory_file(user_id: int, uploaded_file, polygon_format: str) -> tuple[str | None, str | None]:
    if not uploaded_file or not uploaded_file.filename:
        return None, None

    original_name = secure_filename(uploaded_file.filename)
    if not original_name:
        return None, "Не удалось прочитать имя файла территории."

    if not allowed_territory_file(original_name, polygon_format):
        return None, f"Файл не соответствует выбранному формату: {polygon_format}."

    suffix = Path(original_name).suffix.lower()
    stored_name = f"user_{user_id}_{uuid.uuid4().hex[:12]}{suffix}"
    uploaded_file.save(UPLOAD_DIR / stored_name)
    return stored_name, None


def get_user_calculations(user_id: int) -> list[dict[str, Any]]:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT *
            FROM calculations
            WHERE user_id = ?
            ORDER BY created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [normalize_calculation_price(dict(row)) for row in rows]


def get_calculation(user_id: int, calculation_id: int) -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT *
            FROM calculations
            WHERE id = ? AND user_id = ?
            """,
            (calculation_id, user_id),
        ).fetchone()
    return normalize_calculation_price(dict(row)) if row else None


def get_calculation_by_id(calculation_id: int) -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT *
            FROM calculations
            WHERE id = ?
            """,
            (calculation_id,),
        ).fetchone()
    return dict(row) if row else None


def calculation_display_polygon(calculation: dict[str, Any]) -> str:
    if calculation.get("polygon_geojson"):
        return calculation["polygon_geojson"]
    return build_square_polygon_geojson(calculation["region"], float(calculation["area_ha"]))


def polygon_from_geojson(raw_geojson: str | dict[str, Any] | None) -> list[list[float]]:
    if not raw_geojson:
        return []
    try:
        geojson = json.loads(raw_geojson) if isinstance(raw_geojson, str) else raw_geojson
    except json.JSONDecodeError:
        return []

    geometry = geojson.get("geometry") if geojson.get("type") == "Feature" else geojson
    if not isinstance(geometry, dict):
        return []

    if geometry.get("type") == "Polygon":
        coordinates = geometry.get("coordinates") or []
        return ring_to_lat_lng(coordinates[0] if coordinates else [])

    if geometry.get("type") == "MultiPolygon":
        polygons = []
        for polygon in geometry.get("coordinates") or []:
            ring = ring_to_lat_lng(polygon[0] if polygon else [])
            if len(ring) >= 3:
                polygons.append(ring)
        return max(polygons, key=polygon_bbox_area, default=[])

    return []


def ring_to_lat_lng(ring: list[Any]) -> list[list[float]]:
    points: list[list[float]] = []
    for item in ring:
        if not isinstance(item, list | tuple) or len(item) < 2:
            continue
        try:
            lng = float(item[0])
            lat = float(item[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(lat) and math.isfinite(lng):
            points.append([lat, lng])
    if len(points) > 1 and abs(points[0][0] - points[-1][0]) < 1e-10 and abs(points[0][1] - points[-1][1]) < 1e-10:
        points.pop()
    return points


def polygon_bbox(polygon: list[list[float]]) -> dict[str, float]:
    return {
        "south": min(point[0] for point in polygon),
        "north": max(point[0] for point in polygon),
        "west": min(point[1] for point in polygon),
        "east": max(point[1] for point in polygon),
    }


def polygon_bbox_area(polygon: list[list[float]]) -> float:
    if not polygon:
        return 0.0
    bounds = polygon_bbox(polygon)
    return abs((bounds["north"] - bounds["south"]) * (bounds["east"] - bounds["west"]))


def normalize_unit(value: float, minimum: float, maximum: float) -> float:
    if abs(maximum - minimum) < 1e-10:
        return 0.5
    return max(0.0, min(1.0, (value - minimum) / (maximum - minimum)))


def seeded_wave(seed: float, salt: int) -> float:
    raw = math.sin(seed * 41.17 + salt * 13.31) * 43758.5453
    return (raw - math.floor(raw)) * 2 - 1


def regional_offset(region: str) -> float:
    text = (region or "").lower()
    if "ставроп" in text:
        return 7
    if "татарстан" in text:
        return 5
    if "краснодар" in text:
        return 6
    if "ростов" in text:
        return 5
    return 3


def seasonal_offset(period_start: str, period_end: str) -> float:
    months: list[int] = []
    for raw in (period_start, period_end):
        try:
            months.append(datetime.fromisoformat(str(raw)).month)
        except ValueError:
            continue
    if not months:
        return 0.0
    month = sum(months) / len(months)
    return 3.5 * math.sin(((month - 4) / 12) * math.pi * 2)


def gaussian_unit(x: float, y: float, item: dict[str, float]) -> float:
    dx = x - item["x"]
    dy = y - item["y"]
    return item["weight"] * math.exp(-(dx * dx + dy * dy) / (2 * item["radius"] * item["radius"]))


def distance_to_segment_unit(x: float, y: float, start: dict[str, float], end: dict[str, float]) -> float:
    dx = end["x"] - start["x"]
    dy = end["y"] - start["y"]
    length_squared = dx * dx + dy * dy
    t = 0 if length_squared == 0 else max(0, min(1, ((x - start["x"]) * dx + (y - start["y"]) * dy) / length_squared))
    projection_x = start["x"] + t * dx
    projection_y = start["y"] + t * dy
    return math.sqrt((x - projection_x) ** 2 + (y - projection_y) ** 2)


def corridor_influence(x: float, y: float, seed: float) -> float:
    start = {"x": 0.08, "y": 0.58 + seeded_wave(seed, 11) * 0.10}
    end = {"x": 0.92, "y": 0.42 + seeded_wave(seed, 12) * 0.10}
    distance = distance_to_segment_unit(x, y, start, end)
    return 7.5 * math.exp(-(distance * distance) / (2 * 0.055 * 0.055))


def deterministic_texture_for_layer(row: int, col: int, seed: float) -> float:
    coarse = 1.9 * math.sin(row * 0.19 + seed * 2.1) + 1.4 * math.cos(col * 0.17 - seed * 1.7)
    fine = 0.55 * math.sin(row * 0.73 + col * 0.41 + seed)
    return coarse + fine


def presentation_score(lat: float, lng: float, row: int, col: int, context: dict[str, Any]) -> float:
    x = normalize_unit(lng, context["west"], context["east"])
    y = normalize_unit(lat, context["south"], context["north"])
    seed = context["seed"]
    base = 52 + regional_offset(context["region"]) + seasonal_offset(context["period_start"], context["period_end"])
    hotspots = [
        {"x": 0.18 + seeded_wave(seed, 1) * 0.07, "y": 0.72 + seeded_wave(seed, 2) * 0.08, "radius": 0.24, "weight": 18},
        {"x": 0.82 + seeded_wave(seed, 3) * 0.06, "y": 0.30 + seeded_wave(seed, 4) * 0.07, "radius": 0.19, "weight": 14},
        {"x": 0.58 + seeded_wave(seed, 5) * 0.08, "y": 0.54 + seeded_wave(seed, 6) * 0.08, "radius": 0.15, "weight": 9},
    ]
    cooling_zones = [
        {"x": 0.30 + seeded_wave(seed, 7) * 0.08, "y": 0.28 + seeded_wave(seed, 8) * 0.08, "radius": 0.22, "weight": 10},
        {"x": 0.72 + seeded_wave(seed, 9) * 0.08, "y": 0.80 + seeded_wave(seed, 10) * 0.07, "radius": 0.18, "weight": 7},
    ]
    gradient = 6.5 * x + 4.0 * (1 - y)
    positive = sum(gaussian_unit(x, y, hotspot) for hotspot in hotspots)
    negative = sum(gaussian_unit(x, y, zone) for zone in cooling_zones)
    return max(
        0,
        min(
            100,
            base + gradient + corridor_influence(x, y, seed) + positive - negative + deterministic_texture_for_layer(row, col, seed),
        ),
    )


def adaptive_result_cell_size(bounds: dict[str, float], requested_cell_size_m: float, max_tiles: int = RESULT_MAX_TILES) -> int:
    center_lat = (bounds["south"] + bounds["north"]) / 2
    lat_step = requested_cell_size_m / 111_320
    lng_step = requested_cell_size_m / (111_320 * math.cos(math.radians(center_lat)))
    estimated_rows = max(1, math.ceil((bounds["north"] - bounds["south"]) / lat_step))
    estimated_cols = max(1, math.ceil((bounds["east"] - bounds["west"]) / lng_step))
    estimated_tiles = estimated_rows * estimated_cols
    if estimated_tiles <= max_tiles:
        return int(requested_cell_size_m)
    return int(math.ceil((requested_cell_size_m * math.sqrt(estimated_tiles / max_tiles)) / 10) * 10)


def smooth_result_tiles(tiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_cell = {(tile["row"], tile["col"]): tile for tile in tiles}
    smoothed = []
    for tile in tiles:
        total = tile["raw"] * 2.2
        weight = 2.2
        for d_row in range(-1, 2):
            for d_col in range(-1, 2):
                if d_row == 0 and d_col == 0:
                    continue
                neighbor = by_cell.get((tile["row"] + d_row, tile["col"] + d_col))
                if neighbor:
                    total += neighbor["raw"]
                    weight += 1
        item = dict(tile)
        item["raw"] = total / weight
        smoothed.append(item)
    return smoothed


def build_calculation_result_layer(calculation: dict[str, Any], result: dict[str, Any] | None = None) -> dict[str, Any]:
    polygon = polygon_from_geojson(calculation_display_polygon(calculation))
    if len(polygon) < 3:
        polygon = MOCK_POLYGON
    bounds = polygon_bbox(polygon)
    requested_cell_size = float((result or {}).get("cell_size_m") or CELL_SIZE_METERS)
    cell_size = adaptive_result_cell_size(bounds, requested_cell_size)
    center_lat = (bounds["south"] + bounds["north"]) / 2
    lat_step = cell_size / 111_320
    lng_step = cell_size / (111_320 * math.cos(math.radians(center_lat)))
    seed = float(calculation["id"]) * 0.137 + float(calculation.get("area_ha") or 1) * 0.000017
    context = {
        "south": bounds["south"],
        "north": bounds["north"],
        "west": bounds["west"],
        "east": bounds["east"],
        "seed": seed,
        "region": calculation.get("region", ""),
        "period_start": calculation.get("period_start", ""),
        "period_end": calculation.get("period_end", ""),
    }
    raw_tiles: list[dict[str, Any]] = []
    row = 0
    south = bounds["south"]
    while south < bounds["north"]:
        col = 0
        west = bounds["west"]
        while west < bounds["east"]:
            north = south + lat_step
            east = west + lng_step
            if cell_intersects_polygon(south, west, north, east, polygon):
                center_lat_cell = south + lat_step / 2
                center_lng = west + lng_step / 2
                raw_tiles.append(
                    {
                        "row": row,
                        "col": col,
                        "south": south,
                        "west": west,
                        "north": north,
                        "east": east,
                        "raw": presentation_score(center_lat_cell, center_lng, row, col, context),
                    }
                )
            west += lng_step
            col += 1
        south += lat_step
        row += 1

    smoothed = smooth_result_tiles(raw_tiles)
    target_index = int((result or {}).get("emission_index") or build_model_result(calculation, 100)["emission_index"])
    raw_mean = sum(tile["raw"] for tile in smoothed) / max(1, len(smoothed))
    tiles = []
    for index, tile in enumerate(smoothed, start=1):
        value = round(max(0, min(100, tile["raw"] + target_index - raw_mean - 20)))
        tiles.append(
            {
                "id": f"T-{index:04d}",
                "south": round(tile["south"], 8),
                "west": round(tile["west"], 8),
                "north": round(tile["north"], 8),
                "east": round(tile["east"], 8),
                "emission_index": value,
                "level": get_level(value),
                "cell_size_m": cell_size,
            }
        )

    mean_index = round(sum(tile["emission_index"] for tile in tiles) / max(1, len(tiles)))
    return {
        "calculation_id": calculation["id"],
        "region": calculation["region"],
        "period": {"start": calculation["period_start"], "end": calculation["period_end"]},
        "area_ha": round(float(calculation["area_ha"]), 2),
        "cell_size_m": cell_size,
        "cell_count": len(tiles),
        "emission_index": int(mean_index),
        "polygon": polygon,
        "tiles": tiles,
    }


def result_layer_to_geojson(layer: dict[str, Any]) -> dict[str, Any]:
    features = [
        {
            "type": "Feature",
            "properties": {
                "feature_type": "polygon",
                "region": layer["region"],
                "period": f"{layer['period']['start']} - {layer['period']['end']}",
                "emission_index": layer["emission_index"],
                "area_ha": layer["area_ha"],
            },
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[lng, lat] for lat, lng in layer["polygon"]] + [[layer["polygon"][0][1], layer["polygon"][0][0]]]],
            },
        }
    ]
    for tile in layer["tiles"]:
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "feature_type": "tile",
                    "tile_id": tile["id"],
                    "emission_index": tile["emission_index"],
                    "level": tile["level"],
                    "cell_size_m": tile["cell_size_m"],
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        tile_to_polygon([[tile["south"], tile["west"]], [tile["north"], tile["east"]]])
                    ],
                },
            }
        )
    return {"type": "FeatureCollection", "name": f"agrocarbon_result_{layer['calculation_id']}", "features": features}


def load_export_font(size: int, bold: bool = False):
    from PIL import ImageFont

    font_candidates = [
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "arialbd.ttf" if bold else "arial.ttf",
    ]
    for font_path in font_candidates:
        try:
            return ImageFont.truetype(font_path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def hex_to_rgba_tuple(hex_color: str, alpha: int) -> tuple[int, int, int, int]:
    value = hex_color.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16), alpha)


def result_layer_bounds(layer: dict[str, Any]) -> dict[str, float]:
    lats = [point[0] for point in layer.get("polygon", [])]
    lngs = [point[1] for point in layer.get("polygon", [])]
    for tile in layer.get("tiles", []):
        lats.extend([float(tile["south"]), float(tile["north"])])
        lngs.extend([float(tile["west"]), float(tile["east"])])
    return {
        "south": min(lats),
        "north": max(lats),
        "west": min(lngs),
        "east": max(lngs),
    }


def lat_lng_to_world(lat: float, lng: float, zoom: int) -> tuple[float, float]:
    lat = max(-85.05112878, min(85.05112878, lat))
    sin_lat = math.sin(math.radians(lat))
    scale = 256 * (2**zoom)
    x = (lng + 180) / 360 * scale
    y = (0.5 - math.log((1 + sin_lat) / (1 - sin_lat)) / (4 * math.pi)) * scale
    return x, y


def choose_export_view(bounds: dict[str, float], width: int, height: int) -> tuple[int, float]:
    target_width = width * 0.82
    target_height = height * 0.78
    max_source_width = width * 1.95
    max_source_height = height * 1.95
    fallback: tuple[int, float] | None = None

    for zoom in range(18, 3, -1):
        west, north = lat_lng_to_world(bounds["north"], bounds["west"], zoom)
        east, south = lat_lng_to_world(bounds["south"], bounds["east"], zoom)
        bounds_width = max(1.0, abs(east - west))
        bounds_height = max(1.0, abs(south - north))
        scale = min(1.0, target_width / bounds_width, target_height / bounds_height)
        source_width = width / scale
        source_height = height / scale
        candidate = (zoom, scale)
        if fallback is None:
            fallback = candidate
        if source_width <= max_source_width and source_height <= max_source_height:
            return candidate

    return fallback or (4, 1.0)


def choose_export_zoom(bounds: dict[str, float], width: int, height: int) -> int:
    zoom, _ = choose_export_view(bounds, width, height)
    return zoom


def fetch_osm_tile(zoom: int, x: int, y: int):
    from PIL import Image

    tile_count = 2**zoom
    if y < 0 or y >= tile_count:
        return None
    x = x % tile_count
    cache_path = TILE_CACHE_DIR / str(zoom) / str(x) / f"{y}.png"
    if cache_path.exists():
        try:
            return Image.open(cache_path).convert("RGBA")
        except OSError:
            return None

    url = f"https://tile.openstreetmap.org/{zoom}/{x}/{y}.png"
    request = Request(url, headers={"User-Agent": "AgroCarbon diploma export/1.0"})
    try:
        with urlopen(request, timeout=6) as response:
            data = response.read()
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(data)
        return Image.open(io.BytesIO(data)).convert("RGBA")
    except (OSError, HTTPError, URLError, TimeoutError):
        return None


def draw_export_fallback_base(image) -> None:
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image, "RGBA")
    width, height = image.size
    draw.rectangle((0, 0, width, height), fill="#edf3d9")
    for x in range(-160, width + 220, 155):
        draw.line((x, 0, x + 260, height), fill=(207, 218, 190, 170), width=3)
    for y in range(70, height, 115):
        draw.line((0, y, width, y - 38), fill=(214, 204, 165, 155), width=2)
    woods = [
        [(0, 80), (220, 25), (270, 130), (150, 210), (0, 195)],
        [(width - 280, 0), (width, 0), (width, 230), (width - 210, 190)],
        [(40, height - 190), (280, height - 250), (310, height), (0, height)],
        [(width - 310, height - 230), (width, height - 280), (width, height), (width - 360, height)],
    ]
    for polygon in woods:
        draw.polygon(polygon, fill=(156, 204, 142, 135))
    draw.line((0, height * 0.70, width * 0.45, height), fill=(118, 203, 224, 165), width=7)
    draw.line((width * 0.72, 0, width * 0.55, height), fill=(118, 203, 224, 140), width=5)


def paste_clipped_tile(base, tile, x: int, y: int) -> None:
    width, height = base.size
    left = max(0, x)
    top = max(0, y)
    right = min(width, x + 256)
    bottom = min(height, y + 256)
    if right <= left or bottom <= top:
        return
    crop = tile.crop((left - x, top - y, right - x, bottom - y))
    base.alpha_composite(crop, (left, top))


def build_export_base(layer: dict[str, Any], width: int, height: int):
    from PIL import Image

    bounds = result_layer_bounds(layer)
    zoom, scale = choose_export_view(bounds, width, height)
    center_lat = (bounds["south"] + bounds["north"]) / 2
    center_lng = (bounds["west"] + bounds["east"]) / 2
    center_x, center_y = lat_lng_to_world(center_lat, center_lng, zoom)
    source_width = int(math.ceil(width / scale))
    source_height = int(math.ceil(height / scale))
    origin_x = center_x - source_width / 2
    origin_y = center_y - source_height / 2
    source = Image.new("RGBA", (source_width, source_height), "#edf3d9")

    first_tile_x = math.floor(origin_x / 256)
    last_tile_x = math.floor((origin_x + source_width) / 256)
    first_tile_y = math.floor(origin_y / 256)
    last_tile_y = math.floor((origin_y + source_height) / 256)
    loaded_tiles = 0
    for tile_x in range(first_tile_x, last_tile_x + 1):
        for tile_y in range(first_tile_y, last_tile_y + 1):
            tile = fetch_osm_tile(zoom, tile_x, tile_y)
            if tile is None:
                continue
            loaded_tiles += 1
            paste_clipped_tile(source, tile, int(round(tile_x * 256 - origin_x)), int(round(tile_y * 256 - origin_y)))

    if loaded_tiles == 0:
        draw_export_fallback_base(source)

    base = source.resize((width, height), Image.Resampling.LANCZOS) if source.size != (width, height) else source
    viewport = {"zoom": zoom, "origin_x": origin_x, "origin_y": origin_y, "scale": scale}
    return base, viewport, loaded_tiles


def project_export_point(lat: float, lng: float, viewport: dict[str, float]) -> tuple[float, float]:
    x, y = lat_lng_to_world(lat, lng, int(viewport["zoom"]))
    scale = float(viewport.get("scale") or 1.0)
    return (x - viewport["origin_x"]) * scale, (y - viewport["origin_y"]) * scale


def draw_result_layer_overlay(image, layer: dict[str, Any], viewport: dict[str, float]) -> None:
    from PIL import Image, ImageDraw

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    width, height = image.size
    polygon_points = [project_export_point(lat, lng, viewport) for lat, lng in layer["polygon"]]
    if len(polygon_points) >= 3:
        draw.polygon(polygon_points, fill=(102, 126, 46, 18))

    for tile in layer["tiles"]:
        x1, y1 = project_export_point(float(tile["north"]), float(tile["west"]), viewport)
        x2, y2 = project_export_point(float(tile["south"]), float(tile["east"]), viewport)
        left, right = sorted((x1, x2))
        top, bottom = sorted((y1, y2))
        if right < 0 or left > width or bottom < 0 or top > height:
            continue
        cell_width = max(1, right - left)
        outline_width = 2 if cell_width >= 9 else 1
        draw.rectangle(
            (left, top, right, bottom),
            fill=hex_to_rgba_tuple(get_color_by_emission_index(tile["emission_index"]), 132),
            outline=(255, 255, 255, 150),
            width=outline_width,
        )

    if len(polygon_points) >= 3:
        draw.line(polygon_points + [polygon_points[0]], fill=(113, 121, 49, 225), width=5)

    image.alpha_composite(overlay)


def draw_export_legend(image) -> None:
    from PIL import Image, ImageDraw

    width, height = image.size
    legend = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(legend, "RGBA")
    font = load_export_font(20, bold=True)
    small_font = load_export_font(15)
    box_x = 32
    box_y = height - 168
    box_w = 360
    box_h = 130
    draw.rounded_rectangle((box_x + 3, box_y + 4, box_x + box_w + 3, box_y + box_h + 4), radius=18, fill=(0, 0, 0, 26))
    draw.rounded_rectangle((box_x, box_y, box_x + box_w, box_y + box_h), radius=18, fill=(255, 255, 248, 238), outline=(211, 223, 197, 255))

    items = [
        ("#1b7837", "очень низкая", box_x + 22, box_y + 24),
        ("#7bc96f", "низкая", box_x + 222, box_y + 24),
        ("#f2d45c", "средняя", box_x + 22, box_y + 61),
        ("#f28e2b", "высокая", box_x + 222, box_y + 61),
        ("#d9433f", "очень высокая", box_x + 22, box_y + 98),
    ]
    for color, label, x, y in items:
        draw.rounded_rectangle((x, y, x + 22, y + 22), radius=6, fill=hex_to_rgba_tuple(color, 255))
        draw.text((x + 34, y - 1), label, fill=(91, 108, 96, 255), font=font)

    attribution = "© OpenStreetMap contributors"
    text_bbox = draw.textbbox((0, 0), attribution, font=small_font)
    draw.text((width - (text_bbox[2] - text_bbox[0]) - 14, height - 24), attribution, fill=(78, 83, 75, 190), font=small_font)
    image.alpha_composite(legend)


def render_result_layer_image(layer: dict[str, Any], width: int = 1200, height: int = 900):
    from PIL import Image, ImageDraw

    base, viewport, _ = build_export_base(layer, width, height)
    draw_result_layer_overlay(base, layer, viewport)

    output = Image.new("RGBA", (width, height), (255, 255, 255, 0))
    mask = Image.new("L", (width, height), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=28, fill=255)
    output.paste(base, (0, 0), mask)
    outline = ImageDraw.Draw(output, "RGBA")
    outline.rounded_rectangle((0, 0, width - 1, height - 1), radius=28, outline=(207, 225, 193, 255), width=1)
    draw_export_legend(output)
    return output, viewport


def render_result_layer_png(layer: dict[str, Any], width: int = 1200, height: int = 900) -> bytes:
    output, _ = render_result_layer_image(layer, width, height)
    buffer = io.BytesIO()
    output.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def world_to_lat_lng(pixel_x: float, pixel_y: float, zoom: int) -> tuple[float, float]:
    scale = 256 * (2**zoom)
    lng = pixel_x / scale * 360 - 180
    n = math.pi - 2 * math.pi * pixel_y / scale
    lat = math.degrees(math.atan(math.sinh(n)))
    return lat, lng


def web_mercator_xy(lat: float, lng: float) -> tuple[float, float]:
    radius = 6_378_137
    lat = max(-85.05112878, min(85.05112878, lat))
    x = radius * math.radians(lng)
    y = radius * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    return x, y


def render_result_layer_geotiff(layer: dict[str, Any], width: int = 1200, height: int = 900) -> bytes:
    from PIL import Image, TiffImagePlugin

    output, viewport = render_result_layer_image(layer, width, height)
    image = Image.new("RGB", output.size, "#ffffff")
    image.paste(output.convert("RGB"), mask=output.getchannel("A"))

    zoom = int(viewport["zoom"])
    scale = float(viewport.get("scale") or 1.0)
    north_lat, west_lng = world_to_lat_lng(viewport["origin_x"], viewport["origin_y"], zoom)
    south_lat, east_lng = world_to_lat_lng(viewport["origin_x"] + width / scale, viewport["origin_y"] + height / scale, zoom)
    west_x, north_y = web_mercator_xy(north_lat, west_lng)
    east_x, south_y = web_mercator_xy(south_lat, east_lng)
    pixel_scale_x = abs(east_x - west_x) / width
    pixel_scale_y = abs(north_y - south_y) / height

    tiff_info = TiffImagePlugin.ImageFileDirectory_v2()
    tiff_info[270] = "AgroCarbon dynamic result layer"
    tiff_info[305] = "AgroCarbon"
    tiff_info[33550] = (pixel_scale_x, pixel_scale_y, 0.0)
    tiff_info[33922] = (0.0, 0.0, 0.0, west_x, north_y, 0.0)
    tiff_info[34735] = (
        1,
        1,
        0,
        4,
        1024,
        0,
        1,
        1,
        1025,
        0,
        1,
        1,
        3072,
        0,
        1,
        3857,
        3076,
        0,
        1,
        9001,
    )
    tiff_info[34737] = "WGS 84 / Pseudo-Mercator|"

    buffer = io.BytesIO()
    image.save(buffer, format="TIFF", tiffinfo=tiff_info)
    return buffer.getvalue()


CALCULATION_ARTIFACTS = {
    "geojson": {
        "mimetype": "application/geo+json",
        "download_name": "agrocarbon_result.geojson",
        "filename": "result_grid.geojson",
    },
    "png": {
        "mimetype": "image/png",
        "download_name": "agrocarbon_result.png",
        "filename": "result_map.png",
    },
    "geotiff": {
        "mimetype": "image/tiff",
        "download_name": "agrocarbon_result.tif",
        "filename": "result_raster.tif",
    },
}


def calculation_artifact_dir(calculation_id: int) -> Path:
    return RESULTS_DIR / f"calculation_{int(calculation_id)}"


def calculation_artifact_path(calculation_id: int, artifact_type: str) -> Path:
    return calculation_artifact_dir(calculation_id) / CALCULATION_ARTIFACTS[artifact_type]["filename"]


def calculation_artifacts_ready(calculation_id: int) -> bool:
    return all(
        calculation_artifact_path(calculation_id, artifact_type).exists()
        and calculation_artifact_path(calculation_id, artifact_type).stat().st_size > 0
        for artifact_type in CALCULATION_ARTIFACTS
    )


def write_artifact_atomic(path: Path, payload: bytes | str) -> None:
    data = payload.encode("utf-8") if isinstance(payload, str) else payload
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    temp_path.write_bytes(data)
    temp_path.replace(path)


def generate_calculation_artifacts(calculation: dict[str, Any], result: dict[str, Any], force: bool = False) -> None:
    calculation_id = int(calculation["id"])
    if not force and calculation_artifacts_ready(calculation_id):
        return

    layer = build_calculation_result_layer(calculation, result)
    geojson_payload = json.dumps(result_layer_to_geojson(layer), ensure_ascii=False, indent=2)
    write_artifact_atomic(calculation_artifact_path(calculation_id, "geojson"), geojson_payload)
    write_artifact_atomic(calculation_artifact_path(calculation_id, "png"), render_result_layer_png(layer))
    write_artifact_atomic(calculation_artifact_path(calculation_id, "geotiff"), render_result_layer_geotiff(layer))


ARTIFACT_GENERATION_LOCK = threading.Lock()
ARTIFACT_GENERATION_IN_PROGRESS: set[int] = set()


def schedule_calculation_artifacts(calculation: dict[str, Any], result: dict[str, Any], force: bool = False) -> None:
    calculation_id = int(calculation["id"])
    if not force and calculation_artifacts_ready(calculation_id):
        return

    with ARTIFACT_GENERATION_LOCK:
        if calculation_id in ARTIFACT_GENERATION_IN_PROGRESS:
            return
        ARTIFACT_GENERATION_IN_PROGRESS.add(calculation_id)

    def worker() -> None:
        try:
            generate_calculation_artifacts(calculation, result, force=force)
        finally:
            with ARTIFACT_GENERATION_LOCK:
                ARTIFACT_GENERATION_IN_PROGRESS.discard(calculation_id)

    threading.Thread(target=worker, daemon=True).start()


def ensure_calculation_artifacts_available(
    calculation: dict[str, Any],
    result: dict[str, Any],
    wait_seconds: float = 8.0,
) -> bool:
    calculation_id = int(calculation["id"])
    if calculation_artifacts_ready(calculation_id):
        return True

    deadline = datetime.utcnow().timestamp() + wait_seconds
    while datetime.utcnow().timestamp() < deadline:
        with ARTIFACT_GENERATION_LOCK:
            in_progress = calculation_id in ARTIFACT_GENERATION_IN_PROGRESS
        if not in_progress:
            break
        if calculation_artifacts_ready(calculation_id):
            return True
        time.sleep(0.2)

    if not calculation_artifacts_ready(calculation_id):
        generate_calculation_artifacts(calculation, result)
    return calculation_artifacts_ready(calculation_id)


def build_account_stats(calculations: list[dict[str, Any]]) -> dict[str, Any]:
    total_area = sum(float(item["area_ha"]) for item in calculations)
    total_price = sum(float(item["price_rub"]) for item in calculations)
    return {
        "count": len(calculations),
        "total_area": round(total_area, 2),
        "total_price": round(total_price, 2),
    }


def save_request(form_data: dict[str, str], area_ha: float) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO requests (
                name, email, phone, region, area_ha, polygon_format, comment, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                form_data["name"],
                form_data["email"],
                form_data["phone"],
                form_data["region"],
                area_ha,
                form_data["polygon_format"],
                form_data.get("comment", ""),
                datetime.utcnow().isoformat(timespec="seconds"),
            ),
        )


def collection_progress_from_created_at(created_at: str) -> int:
    try:
        started_at = datetime.fromisoformat(created_at)
    except ValueError:
        return 100

    elapsed_seconds = max(0.0, (datetime.utcnow() - started_at).total_seconds())
    return progress_from_timeline(elapsed_seconds, COLLECTION_PROGRESS_TIMELINE)


def progress_from_timeline(elapsed_seconds: float, timeline: list[tuple[float, int]]) -> int:
    progress = timeline[0][1]
    for second, threshold in timeline:
        if elapsed_seconds >= second:
            progress = threshold
        else:
            break
    return progress


def timeline_second_for_progress(progress: int, timeline: list[tuple[float, int]]) -> float:
    if progress <= timeline[0][1]:
        return timeline[0][0]
    for (start_second, start_progress), (end_second, end_progress) in zip(timeline, timeline[1:]):
        if progress <= end_progress:
            span = max(1, end_progress - start_progress)
            ratio = (progress - start_progress) / span
            return start_second + (end_second - start_second) * ratio
    return timeline[-1][0]


def format_timeline_second(seconds: float) -> str:
    return f"00:{int(seconds):02d}"


def collection_stage_for_progress(progress: int) -> dict[str, Any]:
    current = COLLECTION_STAGES[0]
    for stage in COLLECTION_STAGES:
        if progress >= stage[2]:
            current = stage
    return {
        "id": current[0],
        "title": current[1],
        "threshold": current[2],
    }


def build_module_statuses(progress: int) -> list[dict[str, Any]]:
    progress_windows = {
        "sentinel_clouds": (18, 44),
        "landsat_clouds": (20, 48),
        "era5_land": (46, 60),
        "dem_terrain": (58, 72),
        "icesat2_canopy": (68, 80),
        "osm_population": (72, 88),
    }
    status_labels = {
        "waiting": "ожидает",
        "running": "подготовка слоя",
        "ready": "готово",
    }

    modules: list[dict[str, Any]] = []
    for source in DATA_SOURCE_MODULES:
        start_at, ready_at = progress_windows[source["id"]]
        if progress >= ready_at:
            status = "ready"
        elif progress >= start_at:
            status = "running"
        else:
            status = "waiting"

        modules.append(
            {
                **source,
                "status": status,
                "status_label": status_labels[status],
            }
        )
    return modules


def collection_logs(progress: int) -> list[dict[str, str]]:
    logs = []
    for index, (_, title, threshold) in enumerate(COLLECTION_STAGES):
        if threshold <= max(progress, 4):
            logs.append(
                {
                    "time": format_timeline_second(timeline_second_for_progress(threshold, COLLECTION_PROGRESS_TIMELINE)),
                    "message": title,
                }
            )
    return logs


def build_collection_manifest(
    run_id: str,
    progress: int,
    region: str,
    period_start: str,
    period_end: str,
    polygon_name: str,
) -> dict[str, Any]:
    modules = build_module_statuses(progress)
    prepared_sources = sum(1 for module in modules if module["status"] == "ready")
    stage = collection_stage_for_progress(progress)

    return {
        "run_id": run_id,
        "region": region,
        "period": {
            "start": period_start,
            "end": period_end,
        },
        "polygon": {
            "name": polygon_name,
            "crs": "EPSG:4326",
            "area_ha": 22500,
            "center": [55.6760, 52.1420],
        },
        "grid": {
            "cell_size_m": CELL_SIZE_METERS,
            "target_format": "xarray.Dataset",
            "target_crs": "EPSG:4326",
        },
        "stage": stage,
        "progress": progress,
        "sources": modules,
        "quality": {
            "cloud_filtering": "Sentinel-2 + Landsat QA",
            "weather_aggregation": "daily",
            "terrain_features": ["elevation", "slope", "aspect", "curvature"],
            "context_features": ["roads", "settlements", "industrial", "population"],
        },
        "artifacts": [
            "cloud_mask.zarr",
            "era5_land_daily.zarr",
            "dem_features.zarr",
            "osm_context.geojson",
            "prepared_features.parquet",
        ],
        "logs": collection_logs(progress),
        "prepared_sources": prepared_sources,
    }


def build_collection_response(run: dict[str, Any]) -> dict[str, Any]:
    progress = 100 if run["status"] == "completed" else collection_progress_from_created_at(run["created_at"])
    if progress >= 100:
        progress = 100
        status = "completed"
    else:
        status = collection_stage_for_progress(progress)["id"]

    manifest = build_collection_manifest(
        run_id=run["id"],
        progress=progress,
        region=run["region"],
        period_start=run["period_start"],
        period_end=run["period_end"],
        polygon_name=run["polygon_name"],
    )

    return {
        "id": run["id"],
        "region": run["region"],
        "period_start": run["period_start"],
        "period_end": run["period_end"],
        "polygon_name": run["polygon_name"],
        "created_at": run["created_at"],
        "completed_at": run.get("completed_at"),
        "status": status,
        "progress": progress,
        "stage": manifest["stage"],
        "sources": manifest["sources"],
        "logs": manifest["logs"],
        "prepared_sources": manifest["prepared_sources"],
        "source_count": len(DATA_SOURCE_MODULES),
        "manifest": manifest,
    }


def get_latest_data_collection_run(user_id: int) -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT *
            FROM data_collection_runs
            WHERE user_id = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()

    if row is None:
        return None

    row_dict = dict(row)
    manifest = parse_json_object(row_dict.get("manifest_json"))
    if manifest.get("feature_artifact") or manifest.get("artifacts"):
        return {
            "id": row_dict["id"],
            "region": row_dict["region"],
            "period_start": row_dict["period_start"],
            "period_end": row_dict["period_end"],
            "polygon_name": row_dict["polygon_name"],
            "created_at": row_dict["created_at"],
            "completed_at": row_dict.get("completed_at"),
            "status": row_dict["status"],
            "progress": int(manifest.get("progress") or (100 if row_dict["status"] == "completed" else 0)),
            "stage": manifest.get("stage") or collection_stage_for_progress(0),
            "sources": manifest.get("sources") or DATA_SOURCE_MODULES,
            "logs": manifest.get("logs") or [],
            "prepared_sources": int(manifest.get("prepared_sources") or 0),
            "source_count": len(DATA_SOURCE_MODULES),
            "manifest": manifest,
        }

    return build_collection_response(row_dict)


def get_prepared_data_collection_run(user_id: int, calculation: dict[str, Any]) -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT *
            FROM data_collection_runs
            WHERE user_id = ?
              AND status = ?
              AND region = ?
              AND period_start = ?
              AND period_end = ?
            ORDER BY completed_at DESC, created_at DESC
            LIMIT 1
            """,
            (
                user_id,
                "completed",
                calculation["region"],
                calculation["period_start"],
                calculation["period_end"],
            ),
        ).fetchone()

    if row is None:
        return None

    row_dict = dict(row)
    manifest = parse_json_object(row_dict.get("manifest_json"))
    if manifest.get("feature_artifact") or manifest.get("artifacts"):
        return {
            "id": row_dict["id"],
            "region": row_dict["region"],
            "period_start": row_dict["period_start"],
            "period_end": row_dict["period_end"],
            "polygon_name": row_dict["polygon_name"],
            "created_at": row_dict["created_at"],
            "completed_at": row_dict.get("completed_at"),
            "status": row_dict["status"],
            "progress": int(manifest.get("progress") or 100),
            "stage": manifest.get("stage") or collection_stage_for_progress(100),
            "sources": manifest.get("sources") or DATA_SOURCE_MODULES,
            "logs": manifest.get("logs") or [],
            "prepared_sources": int(manifest.get("prepared_sources") or len(DATA_SOURCE_MODULES)),
            "source_count": len(DATA_SOURCE_MODULES),
            "manifest": manifest,
        }

    return build_collection_response(row_dict)


def get_latest_data_collection_run_for_calculation(user_id: int, calculation: dict[str, Any]) -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT *
            FROM data_collection_runs
            WHERE user_id = ?
              AND region = ?
              AND period_start = ?
              AND period_end = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (
                user_id,
                calculation["region"],
                calculation["period_start"],
                calculation["period_end"],
            ),
        ).fetchone()

    if row is None:
        return None

    row_dict = dict(row)
    manifest = parse_json_object(row_dict.get("manifest_json"))
    if manifest.get("feature_artifact") or manifest.get("artifacts"):
        return {
            "id": row_dict["id"],
            "region": row_dict["region"],
            "period_start": row_dict["period_start"],
            "period_end": row_dict["period_end"],
            "polygon_name": row_dict["polygon_name"],
            "created_at": row_dict["created_at"],
            "completed_at": row_dict.get("completed_at"),
            "status": row_dict["status"],
            "progress": int(manifest.get("progress") or (100 if row_dict["status"] == "completed" else 0)),
            "stage": manifest.get("stage") or collection_stage_for_progress(0),
            "sources": manifest.get("sources") or DATA_SOURCE_MODULES,
            "logs": manifest.get("logs") or [],
            "prepared_sources": int(manifest.get("prepared_sources") or 0),
            "source_count": len(DATA_SOURCE_MODULES),
            "manifest": manifest,
        }

    return build_collection_response(row_dict)


def update_collection_run_state(run_id: str, response_payload: dict[str, Any]) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        if response_payload["status"] == "completed":
            connection.execute(
                """
                UPDATE data_collection_runs
                SET status = ?, completed_at = COALESCE(completed_at, ?), manifest_json = ?
                WHERE id = ?
                """,
                (
                    "completed",
                    datetime.utcnow().isoformat(timespec="seconds"),
                    json.dumps(response_payload["manifest"], ensure_ascii=False),
                    run_id,
                ),
            )
        else:
            connection.execute(
                """
                UPDATE data_collection_runs
                SET status = ?, manifest_json = ?
                WHERE id = ?
                """,
                (
                    response_payload["status"],
                    json.dumps(response_payload["manifest"], ensure_ascii=False),
                    run_id,
                ),
            )


def model_progress_from_created_at(created_at: str) -> int:
    try:
        started_at = datetime.fromisoformat(created_at)
    except ValueError:
        return 100

    elapsed_seconds = max(0.0, (datetime.utcnow() - started_at).total_seconds())
    return progress_from_timeline(elapsed_seconds, MODEL_PROGRESS_TIMELINE)


def model_stage_for_progress(progress: int) -> dict[str, Any]:
    current = MODEL_STAGES[0]
    for stage in MODEL_STAGES:
        if progress >= stage[2]:
            current = stage
    return {
        "id": current[0],
        "title": current[1],
        "threshold": current[2],
    }


def model_logs(progress: int) -> list[dict[str, str]]:
    logs = []
    for index, (_, title, threshold) in enumerate(MODEL_STAGES):
        if threshold <= max(progress, 4):
            logs.append(
                {
                    "time": format_timeline_second(timeline_second_for_progress(threshold, MODEL_PROGRESS_TIMELINE)),
                    "message": title,
                }
            )
    return logs


def build_model_result(calculation: dict[str, Any], progress: int) -> dict[str, Any]:
    area = float(calculation["area_ha"])
    months = int(calculation["billing_months"])
    base_index = 58 + min(18, area / 1200) + min(8, months * 1.2)
    emission_index = int(max(18, min(96, round(base_index))))
    level = get_level(emission_index)
    cell_count = max(1, int(round(area / 2.25)))

    return {
        "calculation_id": calculation["id"],
        "region": calculation["region"],
        "period": {
            "start": calculation["period_start"],
            "end": calculation["period_end"],
        },
        "area_ha": round(area, 2),
        "cell_size_m": CELL_SIZE_METERS,
        "cell_count": cell_count,
        "emission_index": emission_index,
        "level": level,
        "interpretation": f"{level} эмиссионная нагрузка",
        "confidence": 0.86,
        "artifacts": [
            "result_grid.geojson",
            "result_map.png",
            "result_raster.tif",
        ],
        "progress": progress,
    }


def build_model_response(run: dict[str, Any], calculation: dict[str, Any]) -> dict[str, Any]:
    progress = 100 if run["status"] == "completed" else model_progress_from_created_at(run["created_at"])
    if progress >= 100:
        progress = 100
        status = "completed"
    else:
        status = model_stage_for_progress(progress)["id"]

    result = build_model_result(calculation, progress)
    return {
        "id": run["id"],
        "calculation_id": calculation["id"],
        "created_at": run["created_at"],
        "completed_at": run.get("completed_at"),
        "status": status,
        "progress": progress,
        "stage": model_stage_for_progress(progress),
        "logs": model_logs(progress),
        "result": result,
    }


def get_latest_model_run(user_id: int, calculation_id: int) -> dict[str, Any] | None:
    calculation = get_calculation(user_id, calculation_id)
    if calculation is None:
        return None

    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT *
            FROM model_runs
            WHERE user_id = ? AND calculation_id = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (user_id, calculation_id),
        ).fetchone()

    if row is None:
        return None
    row_dict = dict(row)
    service_response = None
    if ML_SERVICE_URL:
        service_response = request_json_service("GET", f"{ML_SERVICE_URL}/runs/{row_dict['id']}")
        if service_response:
            update_model_run_state(row_dict["id"], service_response)
            return service_response

    stored_result = parse_json_object(row_dict.get("result_json"))
    if stored_result and row_dict["status"] == "completed":
        return {
            "id": row_dict["id"],
            "calculation_id": calculation["id"],
            "created_at": row_dict["created_at"],
            "completed_at": row_dict.get("completed_at"),
            "status": "completed",
            "progress": int(stored_result.get("progress") or 100),
            "stage": model_stage_for_progress(100),
            "logs": model_logs(100),
            "result": stored_result,
        }

    return build_model_response(row_dict, calculation)


def update_model_run_state(run_id: str, response_payload: dict[str, Any]) -> None:
    completed_calculation_id: int | None = None
    completed_result: dict[str, Any] | None = None
    with sqlite3.connect(DB_PATH) as connection:
        if response_payload["status"] == "completed":
            completed_calculation_id = int(response_payload["calculation_id"])
            completed_result = response_payload["result"]
            connection.execute(
                """
                UPDATE model_runs
                SET status = ?, completed_at = COALESCE(completed_at, ?), result_json = ?
                WHERE id = ?
                """,
                (
                    "completed",
                    datetime.utcnow().isoformat(timespec="seconds"),
                    json.dumps(response_payload["result"], ensure_ascii=False),
                    run_id,
                ),
            )
            connection.execute(
                """
                UPDATE calculations
                SET status = ?
                WHERE id = ?
                """,
                ("расчёт выполнен", response_payload["calculation_id"]),
            )
        else:
            connection.execute(
                """
                UPDATE model_runs
                SET status = ?, result_json = ?
                WHERE id = ?
                """,
                (
                    response_payload["status"],
                    json.dumps(response_payload["result"], ensure_ascii=False),
                    run_id,
                ),
            )

    if completed_calculation_id is not None and completed_result is not None:
        calculation = get_calculation_by_id(completed_calculation_id)
        if calculation is not None:
            schedule_calculation_artifacts(calculation, completed_result)


@app.route("/")
def index():
    return render_template(
        "index.html",
        errors=[],
        form_values={},
        regions=REGION_OPTIONS,
        polygon_formats=POLYGON_FORMAT_OPTIONS,
    )


@app.route("/request", methods=["POST"])
def submit_request():
    form_data = {
        "name": request.form.get("name", "").strip(),
        "email": request.form.get("email", "").strip(),
        "phone": request.form.get("phone", "").strip(),
        "region": request.form.get("region", "").strip(),
        "area_ha": request.form.get("area_ha", "").strip(),
        "polygon_format": request.form.get("polygon_format", "Не указан").strip() or "Не указан",
        "comment": request.form.get("comment", "").strip(),
    }

    errors: list[str] = []
    required_fields = {
        "name": "Укажите имя контактного лица.",
        "email": "Укажите почту.",
        "phone": "Укажите номер телефона.",
        "region": "Выберите регион.",
        "area_ha": "Укажите площадь.",
    }
    for field, message in required_fields.items():
        if not form_data[field]:
            errors.append(message)

    if form_data["email"] and "@" not in form_data["email"]:
        errors.append("Проверьте почту: адрес должен содержать символ @.")

    if form_data["region"] and form_data["region"] not in REGION_OPTIONS:
        errors.append("Выберите регион из списка.")

    area_ha = 0.0
    if form_data["area_ha"]:
        try:
            area_ha = float(form_data["area_ha"].replace(",", "."))
            if area_ha <= 0:
                errors.append("Площадь должна быть положительным числом.")
        except ValueError:
            errors.append("Площадь должна быть числом.")

    if errors:
        return (
            render_template(
                "index.html",
                errors=errors,
                form_values=form_data,
                regions=REGION_OPTIONS,
                polygon_formats=POLYGON_FORMAT_OPTIONS,
            ),
            400,
        )

    save_request(form_data, area_ha)
    return render_template("request_success.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        if get_current_user():
            return redirect(url_for("account"))
        return render_template("register.html", errors=[], form_values={})

    form_values = {
        "name": request.form.get("name", "").strip(),
        "email": request.form.get("email", "").strip().lower(),
    }
    password = request.form.get("password", "")
    password_confirm = request.form.get("password_confirm", "")
    errors: list[str] = []

    if not validate_csrf_token():
        errors.append("Сессия формы устарела. Обновите страницу и попробуйте ещё раз.")
    if not form_values["name"]:
        errors.append("Укажите имя.")
    if "@" not in form_values["email"]:
        errors.append("Укажите корректную почту.")
    if len(password) < 8:
        errors.append("Пароль должен содержать минимум 8 символов.")
    if password != password_confirm:
        errors.append("Пароли не совпадают.")
    if form_values["email"] and get_user_by_email(form_values["email"]):
        errors.append("Пользователь с такой почтой уже зарегистрирован.")

    if errors:
        return render_template("register.html", errors=errors, form_values=form_values), 400

    user_id = create_user(form_values["name"], form_values["email"], password)
    session.clear()
    session["user_id"] = user_id
    return redirect(url_for("account"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        if get_current_user():
            return redirect(url_for("account"))
        return render_template("login.html", errors=[], form_values={}, next_url=request.args.get("next", ""))

    form_values = {"email": request.form.get("email", "").strip().lower()}
    password = request.form.get("password", "")
    next_url = request.form.get("next", "")
    errors: list[str] = []

    if not validate_csrf_token():
        errors.append("Сессия формы устарела. Обновите страницу и попробуйте ещё раз.")

    user = get_user_by_email(form_values["email"])
    if not user or not check_password_hash(user["password_hash"], password):
        errors.append("Почта или пароль указаны неверно.")

    if errors:
        return render_template("login.html", errors=errors, form_values=form_values, next_url=next_url), 400

    session.clear()
    session["user_id"] = user["id"]
    if next_url and next_url.startswith("/"):
        return redirect(next_url)
    return redirect(url_for("account"))


@app.route("/logout", methods=["GET", "POST"])
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/account")
@login_required
def account():
    user = get_current_user()
    calculations = get_user_calculations(user["id"])
    return render_template(
        "account.html",
        calculations=calculations,
        stats=build_account_stats(calculations),
        price_per_hectare_month=PRICE_PER_HECTARE_MONTH,
    )


@app.route("/account/calculations/new", methods=["GET", "POST"])
@login_required
def new_calculation():
    user = get_current_user()
    if request.method == "GET":
        return render_template(
            "calculation_new.html",
            errors=[],
            form_values={
                "title": "",
                "region": "Республика Татарстан",
                "period_start": "2026-05-01",
                "period_end": "2026-05-31",
                "territory_source": "draw",
                "polygon_format": "GeoJSON",
                "area_ha": "",
            },
            regions=REGION_OPTIONS,
            territory_formats=TERRITORY_FORMAT_OPTIONS,
            region_centers=REGION_CENTERS,
            price_per_hectare_month=PRICE_PER_HECTARE_MONTH,
        )

    form_values = {
        "title": request.form.get("title", "").strip(),
        "region": request.form.get("region", "").strip(),
        "period_start": request.form.get("period_start", "").strip(),
        "period_end": request.form.get("period_end", "").strip(),
        "territory_source": request.form.get("territory_source", "draw").strip(),
        "polygon_format": request.form.get("polygon_format", "GeoJSON").strip(),
        "area_ha": request.form.get("area_ha", "").strip().replace(",", "."),
        "polygon_geojson": request.form.get("polygon_geojson", "").strip(),
    }
    errors: list[str] = []

    if not validate_csrf_token():
        errors.append("Сессия формы устарела. Обновите страницу и попробуйте ещё раз.")
    if not form_values["title"]:
        errors.append("Укажите название расчёта.")
    if form_values["region"] not in REGION_OPTIONS:
        errors.append("Выберите регион из списка.")
    if form_values["territory_source"] not in {"draw", "upload"}:
        errors.append("Выберите способ задания территории.")
    if form_values["polygon_format"] not in TERRITORY_FORMAT_OPTIONS:
        errors.append("Выберите формат территории из списка.")

    try:
        billing_months = calculate_billing_months(form_values["period_start"], form_values["period_end"])
    except ValueError:
        billing_months = 0
        errors.append("Проверьте период: дата окончания должна быть не раньше даты начала.")

    try:
        area_ha = float(form_values["area_ha"])
        if area_ha <= 0:
            errors.append("Площадь должна быть положительным числом.")
    except ValueError:
        area_ha = 0.0
        errors.append("Укажите площадь территории в гектарах.")

    polygon_geojson: str | None = None
    uploaded_filename: str | None = None
    if form_values["territory_source"] == "draw":
        if not form_values["polygon_geojson"]:
            errors.append("Нарисуйте полигон на карте.")
        else:
            try:
                parsed_geojson = json.loads(form_values["polygon_geojson"])
                polygon_geojson = json.dumps(parsed_geojson, ensure_ascii=False)
            except json.JSONDecodeError:
                errors.append("Полигон на карте сформирован некорректно.")
        form_values["polygon_format"] = "GeoJSON"
    else:
        uploaded_file = request.files.get("territory_file")
        uploaded_filename, upload_error = save_territory_file(user["id"], uploaded_file, form_values["polygon_format"])
        if upload_error:
            errors.append(upload_error)
        elif not uploaded_filename:
            errors.append("Загрузите файл территории.")
        if form_values["polygon_geojson"]:
            try:
                parsed_geojson = json.loads(form_values["polygon_geojson"])
                polygon_geojson = json.dumps(parsed_geojson, ensure_ascii=False)
            except json.JSONDecodeError:
                polygon_geojson = None
        if uploaded_filename and polygon_geojson is None:
            polygon_geojson = build_square_polygon_geojson(form_values["region"], area_ha)

    if errors:
        return (
            render_template(
                "calculation_new.html",
                errors=errors,
                form_values=form_values,
                regions=REGION_OPTIONS,
                territory_formats=TERRITORY_FORMAT_OPTIONS,
                region_centers=REGION_CENTERS,
                price_per_hectare_month=PRICE_PER_HECTARE_MONTH,
            ),
            400,
        )

    price_rub = calculate_price(area_ha, billing_months)
    with sqlite3.connect(DB_PATH) as connection:
        cursor = connection.execute(
            """
            INSERT INTO calculations (
                user_id, title, region, period_start, period_end, area_ha,
                billing_months, price_rub, territory_source, polygon_format,
                polygon_geojson, uploaded_filename, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user["id"],
                form_values["title"],
                form_values["region"],
                form_values["period_start"],
                form_values["period_end"],
                area_ha,
                billing_months,
                price_rub,
                "нарисован на карте" if form_values["territory_source"] == "draw" else "загружен файлом",
                form_values["polygon_format"],
                polygon_geojson,
                uploaded_filename,
                "расчёт создан",
                datetime.utcnow().isoformat(timespec="seconds"),
            ),
        )
        calculation_id = int(cursor.lastrowid)

    return redirect(url_for("calculation_run", calculation_id=calculation_id))


@app.route("/account/calculations/<int:calculation_id>")
@login_required
def calculation_detail(calculation_id: int):
    user = get_current_user()
    calculation = get_calculation(user["id"], calculation_id)
    if calculation is None:
        return redirect(url_for("account"))
    latest_model_run = get_latest_model_run(user["id"], calculation_id)
    result = latest_model_run["result"] if latest_model_run and latest_model_run["status"] == "completed" else None
    if result:
        schedule_calculation_artifacts(calculation, result)
    return render_template(
        "calculation_detail.html",
        calculation=calculation,
        result=result,
        display_polygon_geojson=calculation_display_polygon(calculation),
        regions=REGION_OPTIONS,
        territory_formats=TERRITORY_FORMAT_OPTIONS,
        region_centers=REGION_CENTERS,
        price_per_hectare_month=PRICE_PER_HECTARE_MONTH,
        result_max_tiles=RESULT_MAX_TILES,
    )


@app.route("/account/calculations/<int:calculation_id>/run")
@login_required
def calculation_run(calculation_id: int):
    user = get_current_user()
    calculation = get_calculation(user["id"], calculation_id)
    if calculation is None:
        return redirect(url_for("account"))
    latest_data_run = get_latest_data_collection_run(user["id"])
    prepared_data_run = get_prepared_data_collection_run(user["id"], calculation)
    return render_template(
        "calculation_run.html",
        calculation=calculation,
        latest_model_run=get_latest_model_run(user["id"], calculation_id),
        latest_data_run=latest_data_run,
        prepared_data_run=prepared_data_run,
        data_ready=prepared_data_run is not None,
    )


@app.route("/api/calculations/<int:calculation_id>/model/start", methods=["POST"])
@login_required
def start_model_run(calculation_id: int):
    user = get_current_user()
    calculation = get_calculation(user["id"], calculation_id)
    if calculation is None:
        return jsonify({"error": "Расчёт не найден"}), 404

    prepared_data_run = get_prepared_data_collection_run(user["id"], calculation)
    if prepared_data_run is None:
        return (
            jsonify(
                {
                    "error": "Перед запуском модели нужно подготовить расчётные слои для этой территории и периода.",
                    "code": "layers_required",
                    "contour_url": url_for("data_pipeline", calculation_id=calculation_id),
                }
            ),
            409,
        )

    run_id = uuid.uuid4().hex[:12]
    created_at = datetime.utcnow().isoformat(timespec="seconds")
    initial_result = build_model_result(calculation, 0)
    prepared_manifest = prepared_data_run["manifest"]
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO model_runs (
                id, user_id, calculation_id, status, created_at, completed_at, result_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                user["id"],
                calculation_id,
                "queued",
                created_at,
                None,
                json.dumps(initial_result, ensure_ascii=False),
            ),
        )
        connection.execute(
            """
            UPDATE calculations
            SET status = ?
            WHERE id = ? AND user_id = ?
            """,
            ("модель запущена", calculation_id, user["id"]),
        )

    response_payload = None
    if ML_SERVICE_URL:
        response_payload = request_json_service(
            "POST",
            f"{ML_SERVICE_URL}/runs",
            {
                "run_id": run_id,
                "user_id": user["id"],
                "calculation": calculation,
                "prepared_manifest": prepared_manifest,
                "created_at": created_at,
            },
        )

    if response_payload is None:
        response_payload = build_model_response(
            {
                "id": run_id,
                "user_id": user["id"],
                "calculation_id": calculation_id,
                "status": "queued",
                "created_at": created_at,
                "completed_at": None,
            },
            calculation,
        )
        schedule_calculation_artifacts(calculation, build_model_result(calculation, 100))
    update_model_run_state(run_id, response_payload)
    return jsonify(response_payload)


@app.route("/api/model-runs/<run_id>")
@login_required
def get_model_run(run_id: str):
    user = get_current_user()
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT *
            FROM model_runs
            WHERE id = ? AND user_id = ?
            """,
            (run_id, user["id"]),
        ).fetchone()

    if row is None:
        return jsonify({"error": "Запуск модели не найден"}), 404

    calculation = get_calculation(user["id"], int(row["calculation_id"]))
    if calculation is None:
        return jsonify({"error": "Расчёт не найден"}), 404

    response_payload = None
    if ML_SERVICE_URL:
        response_payload = request_json_service("GET", f"{ML_SERVICE_URL}/runs/{run_id}")

    if response_payload is None:
        response_payload = build_model_response(dict(row), calculation)
    update_model_run_state(run_id, response_payload)
    return jsonify(response_payload)


@app.route("/data-pipeline")
@login_required
def data_pipeline():
    user = get_current_user()
    selected_calculation = None
    latest_run = get_latest_data_collection_run(user["id"])
    calculation_id = request.args.get("calculation_id", "").strip()
    if calculation_id.isdigit():
        selected_calculation = get_calculation(user["id"], int(calculation_id))
        if selected_calculation is not None:
            latest_run = get_latest_data_collection_run_for_calculation(user["id"], selected_calculation)
    return render_template(
        "data_pipeline.html",
        sources=DATA_SOURCE_MODULES,
        regions=REGION_OPTIONS,
        latest_run=latest_run,
        selected_calculation=selected_calculation,
    )


@app.route("/api/data-collection/start", methods=["POST"])
@login_required
def start_data_collection():
    user = get_current_user()
    payload = request.get_json(silent=True) or request.form
    region = str(payload.get("region") or "Республика Татарстан").strip()
    period_start = str(payload.get("period_start") or "2026-05-01").strip()
    period_end = str(payload.get("period_end") or "2026-05-31").strip()
    polygon_name = str(payload.get("polygon_name") or "Полигон около села Бетьки").strip()

    if not region:
        region = "Республика Татарстан"
    if not period_start:
        period_start = "2026-05-01"
    if not period_end:
        period_end = "2026-05-31"
    if not polygon_name:
        polygon_name = "Полигон около села Бетьки"

    run_id = uuid.uuid4().hex[:12]
    created_at = datetime.utcnow().isoformat(timespec="seconds")
    manifest = build_collection_manifest(
        run_id=run_id,
        progress=0,
        region=region,
        period_start=period_start,
        period_end=period_end,
        polygon_name=polygon_name,
    )

    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO data_collection_runs (
                id, user_id, region, period_start, period_end, polygon_name, status,
                created_at, completed_at, manifest_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                user["id"],
                region,
                period_start,
                period_end,
                polygon_name,
                "queued",
                created_at,
                None,
                json.dumps(manifest, ensure_ascii=False),
            ),
        )

    response_payload = None
    if PARSER_SERVICE_URL:
        response_payload = request_json_service(
            "POST",
            f"{PARSER_SERVICE_URL}/runs",
            {
                "run_id": run_id,
                "region": region,
                "period_start": period_start,
                "period_end": period_end,
                "polygon_name": polygon_name,
                "created_at": created_at,
            },
        )

    if response_payload is None:
        response_payload = build_collection_response(
            {
                "id": run_id,
                "region": region,
                "period_start": period_start,
                "period_end": period_end,
                "polygon_name": polygon_name,
                "status": "queued",
                "created_at": created_at,
                "completed_at": None,
            }
        )
    update_collection_run_state(run_id, response_payload)
    return jsonify(response_payload)


@app.route("/api/data-collection/<run_id>")
@login_required
def get_data_collection(run_id: str):
    user = get_current_user()
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT *
            FROM data_collection_runs
            WHERE id = ? AND user_id = ?
            """,
            (run_id, user["id"]),
        ).fetchone()

    if row is None:
        return jsonify({"error": "Расчётный контур не найден"}), 404

    response_payload = None
    if PARSER_SERVICE_URL:
        response_payload = request_json_service("GET", f"{PARSER_SERVICE_URL}/runs/{run_id}")

    if response_payload is None:
        response_payload = build_collection_response(dict(row))
    update_collection_run_state(run_id, response_payload)
    return jsonify(response_payload)


def get_completed_result_for_calculation(user_id: int, calculation_id: int) -> dict[str, Any] | None:
    calculation = get_calculation(user_id, calculation_id)
    if calculation is None:
        return None

    latest = get_latest_model_run(user_id, calculation_id)
    if latest and latest.get("status") == "completed":
        return latest.get("result")

    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT result_json
            FROM model_runs
            WHERE user_id = ? AND calculation_id = ? AND status = ?
            ORDER BY completed_at DESC, created_at DESC
            LIMIT 1
            """,
            (user_id, calculation_id, "completed"),
        ).fetchone()
    if row is None:
        return None
    result = parse_json_object(row["result_json"])
    return result or None


def get_result_layer_for_calculation(user_id: int, calculation_id: int) -> dict[str, Any] | None:
    calculation = get_calculation(user_id, calculation_id)
    if calculation is None:
        return None

    result = get_completed_result_for_calculation(user_id, calculation_id)
    if result is None:
        result = build_model_result(calculation, 100)
    return build_calculation_result_layer(calculation, result)


@app.route("/api/calculations/<int:calculation_id>/result-layer")
@login_required
def get_calculation_result_layer(calculation_id: int):
    user = get_current_user()
    layer = get_result_layer_for_calculation(user["id"], calculation_id)
    if layer is None:
        return jsonify({"error": "Расчёт не найден"}), 404
    return jsonify(layer)


@app.route("/account/calculations/<int:calculation_id>/download/<artifact_type>")
@login_required
def download_calculation_artifact(calculation_id: int, artifact_type: str):
    user = get_current_user()
    if artifact_type not in CALCULATION_ARTIFACTS:
        return jsonify({"error": "Формат выгрузки не поддерживается"}), 404

    calculation = get_calculation(user["id"], calculation_id)
    if calculation is None:
        return jsonify({"error": "Расчёт не найден"}), 404

    spec = CALCULATION_ARTIFACTS[artifact_type]
    result = get_completed_result_for_calculation(user["id"], calculation_id)
    if result is None:
        return jsonify({"error": "Результат расчёта ещё не сформирован"}), 409
    if not ensure_calculation_artifacts_available(calculation, result):
        return jsonify({"error": "Не удалось подготовить файл результата"}), 500

    path = calculation_artifact_path(calculation_id, artifact_type)
    return send_file(
        path,
        mimetype=spec["mimetype"],
        as_attachment=True,
        download_name=spec["download_name"],
    )


@app.route("/account/calculations/<int:calculation_id>/artifact/<artifact_type>")
@login_required
def view_calculation_artifact(calculation_id: int, artifact_type: str):
    user = get_current_user()
    if artifact_type not in CALCULATION_ARTIFACTS:
        return jsonify({"error": "Формат артефакта не поддерживается"}), 404

    calculation = get_calculation(user["id"], calculation_id)
    if calculation is None:
        return jsonify({"error": "Расчёт не найден"}), 404

    spec = CALCULATION_ARTIFACTS[artifact_type]
    result = get_completed_result_for_calculation(user["id"], calculation_id)
    if result is None:
        return jsonify({"error": "Результат расчёта ещё не сформирован"}), 409
    if not ensure_calculation_artifacts_available(calculation, result):
        return jsonify({"error": "Не удалось подготовить файл результата"}), 500

    path = calculation_artifact_path(calculation_id, artifact_type)
    return send_file(path, mimetype=spec["mimetype"])


def local_db_status() -> dict[str, Any]:
    try:
        with sqlite3.connect(DB_PATH) as connection:
            users = connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            calculations = connection.execute("SELECT COUNT(*) FROM calculations").fetchone()[0]
            model_runs = connection.execute("SELECT COUNT(*) FROM model_runs").fetchone()[0]
            data_runs = connection.execute("SELECT COUNT(*) FROM data_collection_runs").fetchone()[0]
        return {
            "name": "DB",
            "status": "ok",
            "details": {
                "users": users,
                "calculations": calculations,
                "model_runs": model_runs,
                "data_runs": data_runs,
                "path": str(DB_PATH),
            },
        }
    except sqlite3.Error as exc:
        return {"name": "DB", "status": "error", "details": {"error": str(exc)}}


def service_status(name: str, url: str) -> dict[str, Any]:
    if not url:
        return {"name": name, "status": "not_configured", "details": {"message": "адрес сервиса не задан"}}
    payload = request_json_service("GET", f"{url}/health")
    if payload is None:
        return {"name": name, "status": "error", "details": {"url": url}}

    details: dict[str, Any] = {
        "service": payload.get("service", name),
        "url": url,
    }
    if name == "Parsers":
        details.update(
            {
                "modules": payload.get("modules", 0),
                "runs": payload.get("runs", 0),
                "data_dir": payload.get("data_dir", ""),
            }
        )
    elif name == "ML":
        artifacts = payload.get("artifacts") or {}
        metrics = artifacts.get("metrics") or {}
        details.update(
            {
                "runs": payload.get("runs", 0),
                "model_loaded": "да" if artifacts.get("weights_available") else "нет",
                "validation_r2": round(float((metrics.get("validation") or {}).get("r2", 0)), 3),
                "result_dir": payload.get("result_dir", ""),
            }
        )
    else:
        details.update(payload)

    return {"name": name, "status": payload.get("status", "ok"), "details": details}


@app.route("/account/system-status")
@login_required
def system_status():
    services = [
        {"name": "Web", "status": "ok", "details": {"service": "agrocarbon-web", "data_dir": str(DATA_DIR)}},
        local_db_status(),
        service_status("Parsers", PARSER_SERVICE_URL),
        service_status("ML", ML_SERVICE_URL),
    ]
    return render_template("system_status.html", services=services)


@app.route("/example")
def example():
    return render_template(
        "example.html",
        tile_count=len(MOCK_TILES),
        mock_polygon=MOCK_POLYGON,
        mock_tiles=MOCK_TILES,
        cell_size_m=CELL_SIZE_METERS,
    )


@app.route("/download/geojson")
def download_geojson():
    return send_file(
        GEOJSON_PATH,
        mimetype="application/geo+json",
        as_attachment=True,
        download_name="agrocarbon_result.geojson",
    )


@app.route("/download/pdf")
def download_pdf():
    return send_file(
        PDF_PATH,
        mimetype="application/pdf",
        as_attachment=True,
        download_name="agrocarbon_result.pdf",
    )


@app.route("/download/png")
def download_png():
    return send_file(
        PNG_PATH,
        mimetype="image/png",
        as_attachment=True,
        download_name="agrocarbon_result.png",
    )


@app.route("/download/geotiff")
def download_geotiff():
    return send_file(
        TIFF_PATH,
        mimetype="image/tiff",
        as_attachment=True,
        download_name="agrocarbon_result.tif",
    )


init_storage()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
