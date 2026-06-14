import json
import logging
from typing import Any, Union

import ee

from .utils import (
    Point,
    Polygon,
    create_hexagon_precise
)


logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class GeoJsonParser:
    """
    Парсер geojson

    Структура geojson должна быть такая:
    {
    'geometry': 'ee.Geometry',
    'properties':   {
                    'time': ['str'],
                    'is_rectangle': 'NoneType' | 'bool'
                    }
    }
    Где:
    time: [Дата: 'str'] - одна дата
        или [
        начальная_дата: 'str',
        конечная_дата: 'str',
        шаг_по_времени: 'str'] - список дат
    """
    def __init__(self,
                 json_path: str,
                 analyze_around_pixel: bool = False,
                 radius_m: int = 1000):
        """
        Args:
            json_path (str): путь geojson. Пример "/path/geojson" или любой другой
            analyze_around_pixel (bool): флаг анализа области вокруг пикселя
            radius_m (int): радиус вокруг точки

        """
        self.json_path = json_path
        self.analyze_around_pixel = analyze_around_pixel
        self.radius_m = radius_m

        self.data = None
        self.feature = None

        self._validate_params()

        logger.info("Инициализация GeoJsonParser с файлом: %s", json_path)
        self._load_geojson()

    def _validate_params(self) -> None:
        """
        Проверка параметров создания класса

        Raises:
            ValueError: Проверка analyze_around_pixel
            ValueError: Проверка radius_m
        """
        logger.info("Проверка параметров создания класса")

        if not isinstance(self.analyze_around_pixel, bool):
            logger.error("Неправильный тип analyze_around_pixel.")
            raise ValueError("Invalid analyze_around_pixel type. "
            "Current type: %s", type(self.analyze_around_pixel))

        if not isinstance(self.radius_m, int):
            logger.error("Неправильный тип analyze_around_pixel.")
            raise ValueError("Invalid radius_m type. "
            "Current type: %s", type(self.radius_m))

    def _load_geojson(self):
        """
        Загрузка и проверка GEOJSON

        Raises:
            ValueError: Проверка FeatureCollection
            ValueError: Проверка одной Feature
        """
        logger.info("Загрузка geojson из: %s", self.json_path)
        try:
            with open(self.json_path, 'r', encoding="utf-8") as f:
                self.data = json.load(f)

            # Проверка, что это FeatureCollection
            if self.data.get('type') != 'FeatureCollection':
                logger.error("geojson не является FeatureCollection.")
                raise ValueError('Must be a FeatureCollection')

            # Проверка, что только одна feature
            features = self.data.get('features', [])
            if len(features) != 1:
                logger.error("Ожидалась одна feature, получено: %s.", len(features))
                raise ValueError("Need exactly one feature")

            self.feature = features[0]
            logger.info("geojson успешно загружен и проверен.")
        except Exception as e:
            logger.exception("Ошибка при загрузке или проверке geojson.")
            raise e

    def _get_geometry(self) -> Union[Point, Polygon]:
        """
        Извлечение и проверка правильности geometry

        Raises:
            ValueError: Проверка, что тип относится только к 'Point' или 'Polygon'
            ValueError: Проверка, что первая и последняя координата совпадают

        Returns:
            Union[Point, Polygon]: ee.Geometry.Point или ee.Geometry.Polygon
        """
        logger.info("Извлечение геометрии из geojson.")

        try:
            geometry = self.feature.get('geometry')
            geometry_type = geometry.get('type')
            geometry_coordinates = geometry.get('coordinates')

            # Проверка, что тип относится только к 'Point' или 'Polygon'
            if geometry_type not in ['Point', 'Polygon']:
                logger.error("Недопустимый тип geometry: %s", geometry_type)
                raise ValueError("Only Points or Polygons allowed")

            if geometry_type == 'Point':
                logger.info("Geometry — Point.")
                return ee.Geometry.Point(geometry_coordinates)

            # Проверка, что первая и последняя координата совпадают
            if geometry_coordinates[0][0] != geometry_coordinates[0][-1]:
                logger.error("Полигон не замкнут.")
                raise ValueError("Polygon not closed")
            logger.info("Geometry — Polygon.")
            return ee.Geometry.Polygon(geometry_coordinates[0])
        except Exception as e:
            logger.exception("Ошибка при обработке geometry.")
            raise e

    def _get_properties(self) -> dict[str, Any]:
        """
        Извлечение properties из geojson

        Raises:
            ValueError: ee.Geometry.Point и is_rectangle=Union[True, False]
                        поданы вместе
            ValueError: ee.Geometry.Polygon и is_rectangle=None поданы вместе
            ValueError: time не может быть NoneType
            ValueError: time должен быть list

        Returns:
            dict[str, Any]: словарь вида dict[str: list, str: bool]
        """
        logger.info("Извлечение свойств из geojson.")

        try:
            properties = self.feature.get('properties')
            geometry_type = self.feature.get('geometry').get('type')

            # Проверка правильности is_rectangle
            is_rectangle = properties.get('is_rectangle')
            if geometry_type == 'Point' and is_rectangle is not None:
                logger.error("is_rectangle указан для Point.")
                raise ValueError("Points can't have is_rectangle")
            if geometry_type == 'Polygon' and is_rectangle is None:
                logger.error("is_rectangle не указан для Polygon.")
                raise ValueError("Polygons need is_rectangle")

            # Проверка правильности времени
            time_values = properties.get('time')

            if time_values is None:
                logger.error("time не может быть None.")
                raise ValueError("Time cannot be NoneType")
            if not isinstance(time_values, list):
                logger.error("time должен быть списком.")
                raise ValueError("Time should be list or null")
            if len(time_values) != 1 and len(time_values) != 3:
                logger.error("time должен быть датой "
                             "или списком из трех значений дат")
                raise ValueError("Time should have length = 1 or 3. "
                                 f"Current length: {len(time_values)}")

            logger.info("properties успешно извлечены.")
            return {'time': time_values, 'is_rectangle': is_rectangle}
        except Exception as e:
            logger.exception("Ошибка при извлечении properties.")
            raise e

    def _change_geojson_to_analyze_around_pixel(
            self,
            geometry: Point,
            properties: dict[str, Any]
        ) -> dict[str, Any]:
        """Изменение geojson для анализа области вокруг пикселя

        Args:
            geometry (Point): ee.Geometry.Point
            properties (dict[str, Any]): Свойства geojson

        Raises:
            ValueError: Неправильный тип geometry вместе с analyze_around_pixel.

        Returns:
            dict[str, Any]: Новый geojson для анализа области вокруг пикселя
        """

        # будет int, если Point: [0, 1]
        # будет list, если Polygon: [[0, 1], [0, 1], [0, 1], [0, 1]]
        geometry_type = geometry.coordinates().getInfo()[0]

        if not isinstance(geometry_type, (int, float)):
            logger.error("Неправильный тип geometry вместе с analyze_around_pixel.")
            raise ValueError("Invalid geometry type with analyze_around_pixel.")
        try:
            geometry = self.feature.get('geometry')
            geometry_type = geometry.get('type')
            lon, lat = geometry.get('coordinates')

            hexagon = create_hexagon_precise(
                center_lon=lon,
                center_lat=lat,
                radius_m=self.radius_m
            )

            new_geometry = ee.Geometry.Polygon(hexagon)
            new_properties = self._get_properties()
            new_properties["is_rectangle"] = True

            logger.info("Создан новый geojson для analyze_around_pixel")
            return {
                "geometry": new_geometry,
                "properties": new_properties,
                "additional_params": {
                    "analyze_around_pixel": self.analyze_around_pixel
                }
            }
        except Exception as e:
            logger.error("Ошибка при создании нового geojson для analyze_around_pixel")
            raise e

    def parse(self) -> dict[str, Any]:
        """
        Объединение всей parsed data
        Возвращаемая структура:
        {
        'geometry': Union[ee.Geometry.Point, ee.Geometry.Polygon],
        'properties':   {
                        'time': ['str'],
                        'is_rectangle': Union['NoneType', 'bool']
                        }
        }
        Или
        Если analyze_around_pixel=True:
            {
            'geometry': ee.Geometry.Polygon,
            'properties':   {
                            'time': ['str'],
                            'is_rectangle': True
                            },
            'additional_params': {
                                'analyze_around_pixel': True
                                }
            }

        Returns:
            dict[str, Any]: Словарь со структурой выше
        """
        logger.info("Парсинг geojson.")

        try:
            geometry = self._get_geometry()
            properties = self._get_properties()

            if self.analyze_around_pixel is True:
                output = self._change_geojson_to_analyze_around_pixel(
                    geometry=geometry,
                    properties=properties
                )
                return output

            logger.info("Парсинг завершен успешно.")
            return {
                    'geometry': geometry,
                    'properties': properties
                }
        except Exception as e:
            logger.exception("Ошибка при парсинге geojson.")
            raise e
