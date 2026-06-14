from __future__ import annotations

import json
import math
from time import sleep
from typing import Optional, Tuple, Union

import geopandas as gpd
import numpy as np
import xarray as xr
import overpy
from geopy.distance import geodesic
from overpy.exception import OverpassGatewayTimeout
import pandas as pd
import pyproj
from shapely.geometry import LineString, Point, Polygon, box
from shapely import geometry as shapely_base

MAX_DISTANCE = 100_000
RADIUSES = [1_000, 5_000, 10_000]
KONTUR_URL_400_RU = "src/parsers/osm_and_population/kontur_population_RU_20231101.gpkg"
GDF_POPULATION = gpd.read_file(KONTUR_URL_400_RU)
GDF_POPULATION.to_crs("wgs84", inplace=True)
TAGS = [
    # Жилые здания
    ["building", "house",              "Частный дом"],
    ["building", "detached",           "Отдельно стоящий дом"],
    ["building", "farm",               "Фермерское здание"],
    ["building", "semidetached_house", "Дом на 2 квартиры"],
    ["builidng", "bungalow",           "Дача"],

    # Нежилые здания
    ["building", "commercial",         "Коммерческое здание"],
    ["building", "industrial",         "Промышленное здание"],
    ["building", "warehouse",          "Склад"],
    ["building", "train_station",      "Вокзал"],
    ["building", "greenhouse",         "Теплица"],
    ["building", "farm_auxiliary",     "Вспомогательное фермерское"],
    ["building", "barn",               "Сарай"],
    ["building", "bridge",             "Мост"],
    ["building", "toilets",            "Туалеты"],
    ["power", "insulator",             "Электрический изолятор"],
    ["power", "line",                  "Высоковольтная ЛЭП"],
    ["power", "connection",            "Электрическое соединение"],
    ["power", "pole",                  "Электрический столб"],
    ["power", "portal",                "Электрический портал"],
    ["power", "tower",                 "Столб ЛЭП"],
    ["building", "shed",                "Сарай"],

    # Асфальтированные дороги
    ["highway", "motorway",            "Автомагистраль"],
    ["highway", "trunk",               "Скоростная трасса"],
    ["highway", "primary",             "Главная дорога"],
    ["highway", "secondary",           "Второстепенная дорога"],
    ["surface", "paved",               "Дорога с твердым покрытием"],
    ["surface", "concrete",            "Бетонная дорога"],

    # Грунтовые дороги
    ["surface", "unpaved",             "Грунтовое покрытие"],
]

def utm_crs_for(lon, lat):
    zone = int((lon + 180) // 6) + 1
    hemi = 326 if lat >= 0 else 327
    return pyproj.CRS.from_epsg(hemi * 100 + zone)

def process_geojson(
    geojson_path: Optional[str] = None,
    geojson: Optional[dict] = None,
) -> Tuple[shapely_base.BaseGeometry, Optional[list | str]]:
    """
    Разбирает GeoJSON и возвращает буферизованную геометрию + время.

    Parameters
    ----------
    geojson_path : str | None
        Путь к GeoJSON файлу. Если ``None``, берётся словарь ``geojson``.
    geojson : dict | None
        Уже загруженный словарь GeoJSON. Приоритетнее, чем ``geojson_path``.
    buffer : int, default 1000
        Ширина буфера вокруг исходной геометрии в метрах.

    Returns
    -------
    geom : shapely.geometry.base.BaseGeometry
        Геометрия (Point или Polygon) в CRS EPSG:4326, расширенная буфером.
    time : list | str | None
        Поле ``time`` из GeoJSON (см. ТЗ) или ``None``, если не задано.
    """
    if geojson_path:
        with open(geojson_path, "r") as f:
            geojson = json.loads(f.read())
    try:
        time = geojson["features"][0]["properties"]["time"]
        print(f"time is {time}")
    except KeyError:
        time = None
    if geojson["features"][0]["geometry"]["type"] == "Point":
        coords = geojson["features"][0]["geometry"]["coordinates"]
        gdf = gpd.GeoDataFrame(geometry=[Point(coords)], crs="EPSG:4326")
    else:
        coords = geojson["features"][0]["geometry"]["coordinates"][0]
        gdf = gpd.GeoDataFrame(geometry=[Polygon(coords)], crs="EPSG:4326")
    return gdf.geometry.values[0], time

def get_osm_objects(bbox, tag):
    """
    Получает объекты OSM с определенными тегами в указанном bbox и 
    возвращает их в виде GeoDataFrame.

    :param bbox: tuple (south, west, north, east) — координаты bounding box.
    :param tags: dict — теги, по которым фильтруем объекты.
    :return: GeoDataFrame — объекты в виде гео-данных.
    """
    # api = overpy.Overpass(url="http://localhost:8080/api/interpreter")
    api = overpy.Overpass()
    bbox_str = f"({bbox[1]},{bbox[0]},{bbox[3]},{bbox[2]})"
    query = """
    [out:json];
    (
        """
    # Добавляем фильтрацию по тегам для каждого типа объекта (node, way, relation)
    tag_key, tag_value = tag
    query += f"""
        node["{tag_key}"="{tag_value}"]{bbox_str};
        way["{tag_key}"="{tag_value}"]{bbox_str};
        relation["{tag_key}"="{tag_value}"]{bbox_str};
        """

    query += """
    );
    out body;
    """
    result = api.query(query)
    data = []
    geometries = []
    for node in result.nodes:
        data.append({
            "id": node.id,
            "type": "node",
            "tags": node.tags
        })
        geometries.append(Point(float(node.lon), float(node.lat)))
    for way in result.ways:
        try:
            way.get_nodes(resolve_missing=True)
        except overpy.exception.DataIncomplete:
            continue
        coords = [(float(node.lon), float(node.lat)) for node in way.nodes]
        data.append({
            "id": way.id,
            "type": "way",
            "tags": way.tags
        })
        geometries.append(LineString(coords))
    gdf = gpd.GeoDataFrame(data, geometry=geometries, crs="EPSG:4326")

    return gdf

# Функция для вычисления расстояния между точкой и объектом
def calc_dist(point, obj_point, min_dist):
    dist = geodesic((point.y, point.x), (obj_point.y, obj_point.x)).meters
    if dist < min_dist:
        return dist
    return min_dist

# Функция для нахождения ближайшего объекта с учётом различных геометрий
def nearest_m(point_wgs: Point, gdf_wgs: gpd.GeoDataFrame) -> float:
    """
    Возвращает расстояние (км) от `point_wgs` до ближайшего объекта из `gdf_wgs`.
    Оба в EPSG:4326. Работает для любых геометрий.
    """
    # ---------- 1. динамический выбор UTM ----------
    lon, lat = point_wgs.centroid.x, point_wgs.centroid.y
    zone     = int((lon + 180) // 6) + 1
    epsg     = 326 if lat >= 0 else 327
    metric_crs = f"EPSG:{epsg}{zone:02d}"

    # ---------- 2. поиск ближайшего индекса в метрах ----------
    point_m = gpd.GeoSeries([point_wgs], crs=4326).to_crs(metric_crs).iloc[0]
    gdf_m   = gdf_wgs.to_crs(metric_crs)

    dists_m = gdf_m.distance(point_m)            # Series
    idx_min = dists_m.idxmin()                   # индекс ближайшего объекта

    # ---------- 3. точное эллипсоидное расстояние ----------
    geod = pyproj.Geod(ellps="WGS84")
    lon1, lat1 = lon, lat
    lon2, lat2 = gdf_wgs.loc[idx_min, "geometry"].representative_point().coords[0]
    _, _, d_m = geod.inv(lon1, lat1, lon2, lat2)

    return round(d_m)

def calculate_population(point:Point, gdf_pop, radius):
    point_buf = point.buffer(radius)
    intersecting_polygons = gdf_pop[gdf_pop.intersects(point_buf)]
    population = intersecting_polygons["population"].sum()
    return population

def make_grid_from_polygon(
    poly: Union[Polygon, gpd.GeoSeries, gpd.GeoDataFrame],
    cell_size: float,
    *,
    keep_partial: bool = True,
    return_crs: str = "EPSG:4326",
) -> gpd.GeoDataFrame:
    """Генерирует регулярную квадратную сетку поверх заданного полигона.

    Parameters
    ----------
    poly : Polygon | GeoSeries | GeoDataFrame
        Входной полигон (или коллекция).
    cell_size : float
        Сторона квадрата сетки в метрах.
    keep_partial : bool, default ``True``
        ``True`` — включать ячейки, пересекающие полигон;
        ``False`` — только полностью содержащиеся.
    return_crs : str, default ``"EPSG:4326"``
        В каком CRS вернуть результат.

    Returns
    -------
    GeoDataFrame
        Сетка в CRS ``return_crs`` с уникальным столбцом ``id``.
    """
    gs = gpd.GeoSeries([poly] if isinstance(poly, Polygon) else poly, crs="EPSG:4326")

    # подбираем подходящую UTM‑зону по центроиду полигона
    centroid = gs.unary_union.centroid
    utm_code = utm_crs_for(centroid.x, centroid.y)
    gs = gs.to_crs(utm_code)
    src_poly = gs.unary_union

    minx, miny, maxx, maxy = src_poly.bounds
    n_cols = math.ceil((maxx - minx) / cell_size)
    n_rows = math.ceil((maxy - miny) / cell_size)

    # 3) строим сетку
    cells = []
    for i in range(n_cols):
        for j in range(n_rows):
            x0 = minx + i * cell_size
            y0 = miny + j * cell_size
            cell = box(x0, y0, x0 + cell_size, y0 + cell_size)
            if (
                (keep_partial and cell.intersects(src_poly))
                or (not keep_partial and cell.within(src_poly))
            ):
                cells.append(cell)

    gdf = gpd.GeoDataFrame(
        {"id": np.arange(1, len(cells) + 1)}, geometry=cells, crs=utm_code
    )
    if return_crs and return_crs != utm_code:
        gdf = gdf.to_crs(return_crs)
    return gdf

def get_data(geojson: Optional[dict] = None, path: Optional[str]=None) -> xr.Dataset:
    if geojson is None and path is not None:
        with open(path, "r") as f:
            geojson = json.loads(f.read())
    polygon, time = process_geojson(geojson=geojson)
    if isinstance(polygon, Polygon):
        grid = gpd.GeoDataFrame(geometry=[polygon], crs="EPSG:4326")
    else:
        grid = make_grid_from_polygon(poly=polygon, cell_size=1000,
                                    keep_partial=True, return_crs="EPSG:4326")
    crs_for_grid = utm_crs_for(grid.geometry.tolist()[0].centroid.x,
                            grid.geometry.tolist()[0].centroid.y)
    bbox = grid.to_crs(crs_for_grid).buffer(MAX_DISTANCE + 1000).total_bounds
    minx, miny, maxx, maxy = polygon.bounds
    points_tb = Polygon([(minx, miny), (maxx, miny),
                        (maxx, maxy), (minx, maxy), (minx, miny)])
    population_gdf = GDF_POPULATION[GDF_POPULATION.intersects(points_tb.buffer(1))]
    bbox = polygon.bounds

    big_gdf = gpd.GeoDataFrame()
    for el in TAGS:
        print(f"Поиск {el[0]}={el[1]}, {el[2]}")
        try:
            gdf = get_osm_objects(bbox, [el[0], el[1]])
            big_gdf = pd.concat([big_gdf, gdf])
        except OverpassGatewayTimeout:
            sleep(10)
            gdf = get_osm_objects(bbox, [el[0], el[1]])
            big_gdf = pd.concat([big_gdf, gdf])
        print(f"Найдено объектов: {gdf.shape[0]}")
        gdf_len = gdf.shape[0]
        if gdf_len:
            grid[f"Ближайшее {el[2]}, м"] = grid.geometry.apply(
                lambda point: nearest_m(point, gdf)
                )
        else:
            grid[f"Ближайшее_{el[2]}, м"] = [np.nan for _ in range(grid.shape[0])]
    for radius in RADIUSES:
        print(radius)
        crs_for_grid = utm_crs_for(grid.geometry.tolist()[0].centroid.x,
                                grid.geometry.tolist()[0].centroid.y)
        population_gdf_meters = population_gdf.to_crs(crs_for_grid)
        grid[f"Население в радиусе {radius} м"] = grid.to_crs(crs_for_grid).\
            geometry.apply(
            lambda point: calculate_population(
                point,
                population_gdf_meters,
                radius
            )
        )
    grid_centers = grid.geometry.to_crs(crs_for_grid).centroid.to_crs(crs="EPSG:4326")
    lons = grid_centers.x.values.astype(np.float32)
    lats = grid_centers.y.values.astype(np.float32)
    times = np.array([time], dtype="datetime64[ns]")
    data_vars = {}
    for col in grid.columns:
        if col != "geometry":
            arr = grid[col].astype(np.float32).values
            arr_reshaped = arr.reshape(1, len(lats), 1)
            data_vars[col] = (("time", "points", "dummy"), arr_reshaped)

    ds = xr.Dataset(
        data_vars=data_vars,
        coords={
            "lon": ("points", lons),
            "lat": ("points", lats),
            "time": times
        }
    )

    return ds
