"""
Модуль для загрузки данных DEM из Google Earth Engine (GEE) в формате GeoTIFF.
"""

import os
import ee
import geemap
import json
import shutil
import rioxarray
import numpy as np
import rasterio
from rasterio.transform import from_origin

def initialize_gee(project: str):
    """Инициализация проекта в GEE."""
    try:
        ee.Initialize(project=project)
        print("Google Earth Engine успешно инициализирован.")
    except ee.EEException as e:
        print(f"Ошибка инициализации: {e}")
        print("Попробуйте выполнить 'earthengine authenticate'.")

def download_dem(geo_json_path, filename, directory='example_output', buffer_pixels=45, dem_source='COPERNICUS'):
    """
    Загрузка DEM (digital elevation model) из GEE и возврат как xarray DataArray.
    
    Args:
        geo_json_path: путь к GeoJSON файлу
        filename: имя выходного файла
        directory: директория для сохранения
        buffer_pixels: количество дополнительных пикселей вокруг области (по умолчанию 15)
        dem_source: источник DEM ('COPERNICUS' или 'SRTM')
    
    Принимает путь к GeoJSON файлу. Из файла извлекаются координаты из первой Feature.
    Если тип геометрии Point, скачивается значение только для точки.
    Если тип геометрии Polygon, загружается расширенная область с буфером.
    """
    try:
        # Чтение GeoJSON файла
        with open(geo_json_path, "r", encoding="utf-8") as f:
            geojson_data = json.load(f)

        # Создание папки, если её нет
        if not os.path.exists(directory):
            os.makedirs(directory)

        feature = geojson_data["features"][0]
        geometry = feature["geometry"]
        geom_type = geometry["type"]
        time = feature["properties"].get("time", "unknown")
        if time is not None:
            print(f"В GeoJSON файле указано время: {time}'\nВремя не учитывается при загрузке DEM.")
        
        # Выбор источника DEM
        if dem_source.upper() == 'COPERNICUS':
            # Copernicus DEM GLO-30 (30m resolution, более точный)
            dem_collection = ee.ImageCollection("COPERNICUS/DEM/GLO30")
            dem = dem_collection.select('DEM').mosaic()  # Мозаика из всех тайлов
            scale = 30  # 30 метров
            band_name = 'DEM'
            print("Используется Copernicus DEM GLO-30 (30m)")
        else:
            # SRTM (по умолчанию)
            dem = ee.Image("USGS/SRTMGL1_003")
            scale = 30
            band_name = 'elevation'
            print("Используется SRTM GLO-30 (30m)")
        
        # Для точки
        if geom_type == "Point":
            lon, lat = geometry["coordinates"]
            point = ee.Geometry.Point(lon, lat)
            # Получение значения DEM для точки
            sample = dem.sample(region=point, scale=scale).first()

            if sample is None:
                raise ValueError("Не удалось получить значение DEM для точки.")

            dem_value = sample.get(band_name).getInfo()
            print(f"DEM value at point ({lon}, {lat}): {dem_value} m")
            
            # Переводим разрешение (30 м) в градусы (30/111320)
            resolution = scale / 111320
            # Создаем transform так, чтобы центр пикселя был в (lon, lat)
            transform = from_origin(lon - resolution/2, lat + resolution/2, resolution, resolution)
            output_path = os.path.join(directory, filename)

            if os.path.exists(output_path):
                os.remove(output_path)

            with rasterio.open(
                output_path, 'w',
                driver='GTiff',
                height=1, width=1,
                count=1,
                dtype=rasterio.float32,
                crs='EPSG:4326',
                transform=transform,
            ) as dst:
                dst.write(np.array([[dem_value]], dtype=np.float32), 1)
            print(f"Point DEM saved as TIFF at: {output_path}")
            
            # Сохраняем исходные границы (без буфера)
            original_bounds = {"lon1": lon, "lat1": lat, "lon2": lon, "lat2": lat}
        
        elif geom_type == "Polygon":
            # Берем координаты внешнего кольца
            coords = geometry["coordinates"][0]
            lons = [pt[0] for pt in coords]
            lats = [pt[1] for pt in coords]
            lon1, lat1, lon2, lat2 = min(lons), min(lats), max(lons), max(lats)
            
            # Сохраняем исходные границы
            original_bounds = {"lon1": lon1, "lat1": lat1, "lon2": lon2, "lat2": lat2}
            print(f"Исходные границы области: {original_bounds}")
            
            # РАСШИРЯЕМ область на buffer_pixels * 30м (в градусах)
            buffer_degrees = buffer_pixels * scale / 111320  # ~0.00027 градусов на пиксель
            lon1_buffered = lon1 - buffer_degrees
            lat1_buffered = lat1 - buffer_degrees
            lon2_buffered = lon2 + buffer_degrees
            lat2_buffered = lat2 + buffer_degrees
            
            print(f"Расширенная область (буфер {buffer_pixels} пикселей): "
                  f"[{lon1_buffered:.6f}, {lat1_buffered:.6f}, {lon2_buffered:.6f}, {lat2_buffered:.6f}]")
            
            # Определение РАСШИРЕННОГО региона
            region = ee.Geometry.Rectangle([lon1_buffered, lat1_buffered, lon2_buffered, lat2_buffered])
            
            # Обрезка DEM по расширенному региону
            dem_clipped = dem.clip(region)
            
            # Временный файл
            temp_file = filename
            
            # Экспорт изображения
            geemap.ee_export_image(
                dem_clipped,
                filename=temp_file,
                scale=scale,
                region=region,
                file_per_band=False
            )
            
            # Перемещение в указанную директорию
            output_path = os.path.join(directory, filename)
            if os.path.exists(output_path):
                os.remove(output_path)
            shutil.move(temp_file, output_path)
            print(f"[OK] DEM загружен: {output_path}")
        else:
            raise ValueError(f"Unsupported geometry type: {geom_type}")
        
        # Загрузка DEM как xarray DataArray
        dem_xarray = rioxarray.open_rasterio(output_path)
        
        # Сохраняем исходные границы как атрибут в TIFF через теги
        with rasterio.open(output_path, 'r+') as dst:
            dst.update_tags(
                original_lon1=original_bounds['lon1'],
                original_lat1=original_bounds['lat1'],
                original_lon2=original_bounds['lon2'],
                original_lat2=original_bounds['lat2'],
                dem_source=dem_source
            )
        
        # Перечитываем с обновлёнными тегами
        dem_xarray = rioxarray.open_rasterio(output_path)
        dem_xarray.attrs['original_bounds'] = original_bounds
        dem_xarray.attrs['dem_source'] = dem_source
        
        print(f"[OK] Исходные границы сохранены: {original_bounds}")
        
        return dem_xarray
    except Exception as e:
        print(f"[ERROR] Error downloading DEM: {e}")
        return None