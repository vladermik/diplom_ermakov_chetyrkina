import zipfile
import shutil
import cdsapi
import isodate
import numpy as np
import pandas as pd
import xarray as xr
from datetime import datetime
import logging
import os
from shapely.geometry import shape, Point, Polygon
import cfgrib
import warnings
from math import cos, radians
import isodate  # для разбора P1DT12H

# Игнорируем предупреждения от cfgrib
warnings.filterwarnings("ignore", category=RuntimeWarning)

# Настройка логирования
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)

CDS_API_URL = "https://cds.climate.copernicus.eu/api"
CDS_API_KEY = "e0b64b64-0370-4962-afab-026433ab8dce" 
DATASET_NAME = "reanalysis-era5-land"
TEMP_DIR = "temp_extracted"
MIN_AREA_SIZE = 0.1  # минимальный размер области в градусах


def remove_nan_values(ds: xr.Dataset, method: str = 'interpolate', max_gap: int = 3) -> xr.Dataset:
    """
    Удаляет или заполняет NaN значения в датасете.
    
    Parameters:
    -----------
    ds : xr.Dataset
        Входной датасет с NaN значениями
    method : str
        Метод обработки NaN:
        - 'drop': удалить все строки/столбцы с NaN
        - 'interpolate': интерполяция по времени и пространству
        - 'fill': заполнение соседними значениями
        - 'zero': заполнение нулями
    max_gap : int
        Максимальный размер пропуска для интерполяции
    
    Returns:
    --------
    xr.Dataset
        Датсет без NaN значений
    """
    if not ds.data_vars:
        return ds
    
    var_name = list(ds.data_vars.keys())[0]
    data_array = ds[var_name]
    
    # Статистика до обработки
    nan_before = data_array.isnull().sum().item()
    total_values = data_array.size
    
    if nan_before == 0:
        logging.info("NaN значений не обнаружено")
        return ds
    
    logging.info(f"Обнаружено NaN значений: {nan_before} ({nan_before/total_values*100:.2f}%)")
    
    if method == 'drop':
        # Удаляем временные срезы, где все значения NaN
        time_mask = data_array.isnull().all(dim=['latitude', 'longitude'])
        ds_clean = ds.isel(time=~time_mask)
        
        # Удаляем пространственные точки, где все значения NaN
        spatial_mask = data_array.isnull().all(dim='time')
        ds_clean = ds_clean.where(~spatial_mask, drop=True)
        
        logging.info(f"Удалено временных срезов: {time_mask.sum().item()}")
        logging.info(f"Удалено пространственных точек: {spatial_mask.sum().item()}")
        
    elif method == 'interpolate':
        # Интерполяция сначала по времени, затем по пространству
        ds_clean = ds.copy()
        
        # Интерполяция по времени
        if 'time' in data_array.dims and len(data_array.time) > 1:
            ds_clean[var_name] = data_array.interpolate_na(
                dim='time', 
                method='linear',
                fill_value="extrapolate",
                limit=max_gap
            )
            logging.info("Выполнена временная интерполяция")
        
        # Интерполяция по пространству
        if 'latitude' in data_array.dims and 'longitude' in data_array.dims:
            ds_clean[var_name] = ds_clean[var_name].interpolate_na(
                dim='longitude', 
                method='linear',
                fill_value="extrapolate"
            ).interpolate_na(
                dim='latitude',
                method='linear',
                fill_value="extrapolate"
            )
            logging.info("Выполнена пространственная интерполяция")
            
    elif method == 'fill':
        # Заполнение соседними значениями
        ds_clean = ds.copy()
        ds_clean[var_name] = data_array.ffill(dim='time').bfill(dim='time')
        logging.info("Выполнено заполнение соседними значениями")
        
    elif method == 'zero':
        # Заполнение нулями
        ds_clean = ds.copy()
        ds_clean[var_name] = data_array.fillna(0)
        logging.info("Выполнено заполнение нулями")
    
    else:
        logging.warning(f"Неизвестный метод {method}, возвращаем исходные данные")
        return ds
    
    # Статистика после обработки
    nan_after = ds_clean[var_name].isnull().sum().item()
    removed_nan = nan_before - nan_after
    logging.info(f"Удалено NaN значений: {removed_nan} ({removed_nan/nan_before*100:.1f}%)")
    logging.info(f"Осталось NaN: {nan_after} ({nan_after/total_values*100:.2f}%)")
    
    return ds_clean


def adjust_area_size(lat_range: tuple, lon_range: tuple) -> tuple:
    """Корректирует размер области до минимального MIN_AREA_SIZE×MIN_AREA_SIZE градусов."""
    lat_diff = lat_range[1] - lat_range[0]
    lon_diff = lon_range[1] - lon_range[0]

    if lat_diff >= MIN_AREA_SIZE and lon_diff >= MIN_AREA_SIZE:
        return lat_range, lon_range

    center_lat = (lat_range[0] + lat_range[1]) / 2
    center_lon = (lon_range[0] + lon_range[1]) / 2

    if lat_diff < MIN_AREA_SIZE:
        new_min_lat = center_lat - MIN_AREA_SIZE / 2
        new_max_lat = center_lat + MIN_AREA_SIZE / 2
    else:
        new_min_lat, new_max_lat = lat_range

    if lon_diff < MIN_AREA_SIZE:
        if abs(center_lat) >= 89.9:  # защита от деления на ноль
            lon_adjustment = MIN_AREA_SIZE
        else:
            lon_adjustment = MIN_AREA_SIZE / cos(radians(center_lat))
        new_min_lon = center_lon - lon_adjustment / 2
        new_max_lon = center_lon + lon_adjustment / 2
    else:
        new_min_lon, new_max_lon = lon_range

    return (new_min_lat, new_max_lat), (new_min_lon, new_max_lon)


def parse_geojson(geojson: dict):
    """Парсинг GeoJSON с поддержкой time = [start, end, step]"""
    try:
        feature = geojson["features"][0]
        geometry = shape(feature["geometry"])
        props = feature.get("properties", {})
    except Exception as e:
        raise ValueError(f"Ошибка в формате GeoJSON: {e}")

    # координаты области
    if isinstance(geometry, Point):
        lat_range = (geometry.y, geometry.y)
        lon_range = (geometry.x, geometry.x)
    elif isinstance(geometry, Polygon):
        b = geometry.bounds  # minx, miny, maxx, maxy
        lat_range = (b[1], b[3])
        lon_range = (b[0], b[2])
    else:
        raise ValueError("GeoJSON должен содержать Point или Polygon.")

    is_rectangle = props.get("is_rectangle", False)

    # обработка time
    time_period = props.get("time", None)
    if time_period is None or not isinstance(time_period, list):
        raise ValueError("В GeoJSON 'properties.time' должен быть список.")

    # --- формат [start, end, step] ---
    if len(time_period) == 3:
        try:
            start = pd.to_datetime(time_period[0])
            end = pd.to_datetime(time_period[1])
            step = isodate.parse_duration(time_period[2])  # PnDTnHnM
            step_hours = int(step.total_seconds() // 3600)
            dates = pd.date_range(start=start, end=end, freq=f"{step_hours}H")
            dates = [d.strftime("%Y-%m-%dT%H:%M:%S") for d in dates]
        except Exception as e:
            raise ValueError(f"Ошибка при обработке времени (start/end/step): {e}")

    # --- формат списка дат ---
    else:
        try:
            dates = [pd.to_datetime(d).strftime("%Y-%m-%dT%H:%M:%S") for d in time_period]
        except Exception:
            raise ValueError("Некорректный формат даты. Используйте YYYY-MM-DD или YYYY-MM-DDTHH:MM:SS.")

    return lat_range, lon_range, dates, is_rectangle


def fetch_process_xarray(geojson: dict, clean_nan: bool = True, nan_method: str = 'interpolate') -> xr.Dataset:
    """Получает 'surface_solar_radiation_downwards' из ERA5-Land для геометрии и периода"""

    lat_range, lon_range, date_list, is_rectangle = parse_geojson(geojson)
    logging.info(f"Используемая область: lat={lat_range}, lon={lon_range}, is_rectangle={is_rectangle}")

    try:
        client = cdsapi.Client(url=CDS_API_URL, key=CDS_API_KEY)
    except Exception as e:
        raise Exception(f"Ошибка при инициализации CDS API клиента: {e}")

    def grib_to_da(grib_path: str, dt: str) -> xr.DataArray:
        try:
            ds_grib = cfgrib.open_dataset(grib_path, decode_timedelta=False)
            if "ssrd" not in ds_grib.variables:
                raise ValueError("В GRIB нет переменной 'ssrd'.")

            data = ds_grib["ssrd"].values
            if data.ndim == 3:
                data = data.mean(axis=0)

            lat_vals = ds_grib["latitude"].values
            lon_vals = ds_grib["longitude"].values

            da = xr.DataArray(
                data,
                dims=("latitude", "longitude"),
                coords={"latitude": lat_vals, "longitude": lon_vals},
                name="solar_radiation",
                attrs={"units": "J/m^2"},
            )

            t = pd.to_datetime(dt)
            da = da.expand_dims(time=[t])

            if da.latitude.ndim == 1 and da.latitude[0] > da.latitude[-1]:
                da = da.sortby("latitude")
            if da.longitude.ndim == 1 and da.longitude[0] > da.longitude[-1]:
                da = da.sortby("longitude")

            return da.transpose("time", "latitude", "longitude")

        except Exception as e:
            logging.error(f"Ошибка при обработке GRIB {grib_path}: {e}")
            raise

    def fetch_datetime(dt: str) -> xr.DataArray | None:
        t = pd.to_datetime(dt)
        year, month, day, hour = t.strftime("%Y %m %d %H").split()

        request = {
            "variable": "surface_solar_radiation_downwards",
            "product_type": "reanalysis",
            "year": year,
            "month": month,
            "day": day,
            "time": [f"{hour}:00"],
            "format": "zip",
            "area": [lat_range[1], lon_range[0], lat_range[0], lon_range[1]],
        }

        target_zip = f"solar_radiation_{safe_filename(dt)}.zip"
        extract_folder = f"{TEMP_DIR}_{dt.replace(':','_')}"
        os.makedirs(extract_folder, exist_ok=True)

        try:
            logging.info(f"Скачивание данных за {dt} …")
            client.retrieve(DATASET_NAME, request, target_zip)

            with zipfile.ZipFile(target_zip, "r") as z:
                members = z.namelist()
                z.extractall(extract_folder)
                grib_file = next(
                    (f for f in members if f.lower().endswith((".grib", ".grb"))), None
                )
                if not grib_file:
                    raise FileNotFoundError("В архиве не найден GRIB-файл.")
            grib_path = os.path.join(extract_folder, grib_file)

            return grib_to_da(grib_path, dt)

        except Exception as e:
            logging.error(f"Ошибка за {dt}: {e}")
            return None
        finally:
            try:
                if os.path.exists(target_zip):
                    os.remove(target_zip)
                if os.path.exists(extract_folder):
                    shutil.rmtree(extract_folder)
            except OSError as e:
                logging.warning(f"Не удалось удалить временные файлы: {e}")

    slices: list[xr.DataArray] = []
    for dt in date_list:
        da = fetch_datetime(dt)
        if da is not None:
            slices.append(da)

    if not slices:
        logging.warning("Не удалось получить данные ни за одну дату/время.")
        return xr.Dataset()

    try:
        da_all = xr.concat(slices, dim="time")
        ds = (
            xr.Dataset({"solar_radiation": da_all})
            .sortby("time")
            .sortby("latitude")
            .sortby("longitude")
        )
        ds.attrs = {
            "source": "CDS API",
            "dataset": DATASET_NAME,
            "variable": "surface_solar_radiation_downwards",
            "units": "J/m^2",
            "processing_date": datetime.now().isoformat(),
            "original_area": f"lat: {lat_range}, lon: {lon_range}, is_rectangle={is_rectangle}",
        }
        
        # Обработка NaN значений
        if clean_nan and ds.data_vars:
            logging.info(f"Применение метода очистки NaN: {nan_method}")
            ds = remove_nan_values(ds, method=nan_method)
        
        return ds
    except Exception as e:
        logging.error(f"Ошибка при формировании xarray.Dataset: {e}")
        return xr.Dataset()

def safe_filename(date_str: str) -> str:
    """
    Превращает дату-время в безопасное имя файла для Windows.
    """
    return date_str.replace(":", "-").replace("T", "_")


# Пример использования
example_geojson = {
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "properties": {
        "time": [
          "2024-10-05T14:00:00",
          "2024-10-08T14:00:00",
          "P1DT12H"
        ],
        "is_rectangle": False
      },
      "geometry": {
        "coordinates": [
          [
            [131.085, 42.84],
            [131.085, 42.93],
            [131.208, 42.93],
            [131.208, 42.84],
            [131.085, 42.84]
          ]
        ],
        "type": "Polygon"
      }
    }
  ]
}

try:
    # Теперь можно выбрать метод очистки NaN
    ds_result = fetch_process_xarray(
        example_geojson, 
        clean_nan=True, 
        nan_method='interpolate'  # 'drop', 'interpolate', 'fill', 'zero'
    )

    if ds_result.data_vars and not ds_result.to_array().isnull().all().item():
        print(ds_result)
        output_file = "solar_radiation_data.nc"
        ds_result.to_netcdf(output_file)
        logging.info(f"Данные сохранены в {output_file}")
        
        # Проверка результата
        final_nan_count = ds_result.solar_radiation.isnull().sum().item()
        if final_nan_count == 0:
            logging.info("Все NaN значения успешно удалены!")
        else:
            logging.info(f"Осталось NaN значений: {final_nan_count}")
            
    else:
        logging.warning("Получены пустые данные, файл не сохранен")

except Exception as e:
    logging.error(f"Ошибка при выполнении: {e}")

