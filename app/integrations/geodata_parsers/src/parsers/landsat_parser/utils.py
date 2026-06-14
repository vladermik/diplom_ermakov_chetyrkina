from typing import (
    TypeAlias,
    Union
)

import ee
import numpy as np

from .constants import EARTH_RADIUS, SQRT3
import logging

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


Point: TypeAlias = ee.Geometry
Polygon: TypeAlias = ee.Geometry
Geometry = Union[Point, Polygon]


def get_structure(d: dict) -> dict:
    """Получение структуры словаря (geojson)

    Args:
        d (dict): geojson

    Returns:
        dict: структура
    """
    if isinstance(d, dict):
        return {key: get_structure(value) for key, value in d.items()}
    if isinstance(d, list):
        if len(d) > 0:
            return [get_structure(d[0])]
        return []
    return type(d).__name__



def lonlat_to_mercator(lon: float, lat: float) -> tuple[float, float]:
    """Конвертирует географические координаты в проекцию Меркатора.

    Args:
        lon (float): Долгота в градусах
        lat (float): Широта в градусах

    Returns:
        Tuple[float, float]: Координаты (x, y) в метрах в проекции Меркатора
    """
    try:
        lon_rad = np.radians(lon)
        lat_rad = np.radians(lat)

        x = EARTH_RADIUS * lon_rad
        y = EARTH_RADIUS * np.log(np.tan(np.pi/4 + lat_rad/2))

        logger.debug(f"Converted ({lon}, {lat}) to Mercator ({x:.2f}, {y:.2f})")
        return float(x), float(y)
    except Exception as e:
        logger.error(f"Error converting to Mercator: {e}")
        raise e


def mercator_to_lonlat(x: float, y: float) -> tuple[float, float]:
    """Конвертирует координаты Меркатора в географические координаты.

    Args:
        x (float): X-координата в метрах в проекции Меркатора
        y (float): Y-координата в метрах в проекции Меркатора

    Returns:
        Tuple[float, float]: Долгота и широта в градусах
    """
    try:
        lon = np.degrees(x / EARTH_RADIUS)
        lat = np.degrees(np.arctan(np.sinh(y / EARTH_RADIUS)))

        logger.debug(f"Converted Mercator ({x:.2f}, {y:.2f}) "
                     f"to ({lon:.6f}, {lat:.6f})")
        return lon, lat
    except Exception as e:
        logger.error(f"Error converting from Mercator: {e}")
        raise


def create_hexagon_precise(
        center_lon: float,
        center_lat: float,
        radius_m: float,
        rotation_deg: float = 0.0
    ) -> np.ndarray:
    """Создает шестиугольник с заданным радиусом в проекции Меркатора.

    Args:
        center_lon (float): Долгота центра в градусах
        center_lat (float): Широта центра в градусах
        radius_m (float): Расстояние от центра до середины стороны
            в метрах
        rotation_deg (float, optional): Поворот шестиугольника в градусах.
            Defaults to 0.0

    Raises:
        ValueError: Если radius_m <= 0
        ValueError: Если координаты выходят за допустимые пределы

    Returns:
        np.ndarray: Массив вершин шестиугольника формата (7, 2),
            где последняя точка равна первой
    """
    if radius_m <= 0:
        error_msg = f"Радиус должен быть положительным, получено: {radius_m}"
        logger.error(error_msg)
        raise ValueError(error_msg)

    if not (-180 <= center_lon <= 180 and -90 <= center_lat <= 90):
        error_msg = "Недопустимые координаты центра: "
        "(%s, %s)" % (center_lon, center_lat)
        logger.error(error_msg)
        raise ValueError(error_msg)

    try:
        logger.info("Создание шестиугольника с центром (%s, %s), радиус = %s м",
                    center_lon, center_lat, radius_m)

        # Конвертируем центр в Меркатор
        x_center, y_center = lonlat_to_mercator(center_lon, center_lat)

        # Расстояние от центра до вершины шестиугольника в метрах
        vertex_distance = radius_m * 2 / SQRT3

        # Углы для 6 вершин шестиугольника с поворотом
        angles = np.radians(np.arange(0, 360, 60) + rotation_deg)

        # Координаты вершин в Меркаторе
        x_vertices = x_center + vertex_distance * np.cos(angles)
        y_vertices = y_center + vertex_distance * np.sin(angles)

        # Конвертация обратно в географические координаты
        vertices = np.empty((6, 2), dtype=np.float64)
        for i in range(6):
            lon_i, lat_i = mercator_to_lonlat(x_vertices[i], y_vertices[i])
            vertices[i] = [lon_i, lat_i]

        # Добавление первой вершины в конец для замыкания полигона
        vertices = np.vstack([vertices, vertices[0]])

        logger.info("Шестиугольник создан. Вершины: %s точек", len(vertices))
        return vertices.tolist()

    except Exception as e:
        logger.error(f"Ошибка при создании шестиугольника: {e}")
        raise


def meters_to_degrees(
        meters: Union[int, float],
        lat_deg: Union[int, float]
    ) -> tuple[float, float]:
    """
    Преобразует расстояние в метрах в градусы долготы и широты на заданной широте.

    Args:
        meters (Union[int, float]): Расстояние в метрах
        lat_deg (Union[int, float]): Широта в градусах для корректного
            расчета долготы

    Returns:
        tuple[float, float]: (долгота в градусах, широта в градусах),
            соответствующие заданному расстоянию в метрах
    """
    earth_radius = 6371000

    try:
        logger.info("Преобразование %s метров в градусы на широте %s",
                    meters, lat_deg)

        # Конвертация широты в радианы для расчета косинуса
        lat_rad = np.radians(lat_deg)
        cos_lat = np.cos(lat_rad)

        # Долгота (зависит от широты)
        lon_deg = meters * 360 / (2 * np.pi * earth_radius * cos_lat)
        lon_deg = np.where(np.abs(lat_deg) >= 90, np.inf, lon_deg)

        # Широта (не зависит от широты)
        lat_span = meters * 360 / (2 * np.pi * earth_radius)

        return np.round(float(lon_deg), 8), lat_span
    except Exception as e:
        logger.error(f"Ошибка при преобразовании метров в градусы.")
        raise e
