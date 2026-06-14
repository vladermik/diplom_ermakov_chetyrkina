"""
Модуль calculations.py

Здесь реализуются функции для расчета топографических атрибутов на основе DEM.
"""
import numpy as np
from pyproj import CRS, Transformer
from pyproj.aoi import AreaOfInterest
from pyproj.database import query_utm_crs_info
import xdem

try:
    from .utils import combine_xarrays
except ImportError:  # pragma: no cover
    from src.utils import combine_xarrays
import xarray as xr
from rasterio.transform import from_bounds
import rioxarray as rxr
import rasterio

def get_utm_crs(lat, lon):
    """Получить UTM CRS на основе координат."""
    utm_crs_list = query_utm_crs_info(
        datum_name="WGS 84",
        area_of_interest=AreaOfInterest(
            west_lon_degree=lon,
            south_lat_degree=lat,
            east_lon_degree=lon,
            north_lat_degree=lat,
        ),
    )
    utm_crs = CRS.from_epsg(utm_crs_list[0].code)
    return utm_crs

def crop_to_original_bounds(dataset, original_bounds_wgs84):
    """
    Обрезает Dataset до исходных границ (удаляет буферную зону).
    
    Args:
        dataset: xarray.Dataset с координатами latitude, longitude (в WGS84)
        original_bounds_wgs84: dict с ключами lon1, lat1, lon2, lat2
    
    Returns:
        Обрезанный Dataset
    """
    lon1 = original_bounds_wgs84['lon1']
    lat1 = original_bounds_wgs84['lat1']
    lon2 = original_bounds_wgs84['lon2']
    lat2 = original_bounds_wgs84['lat2']
    
    # Находим индексы ближайших точек
    # longitude
    lon_coords = dataset.coords['longitude'].values
    lon_mask = (lon_coords >= lon1) & (lon_coords <= lon2)
    
    # latitude
    lat_coords = dataset.coords['latitude'].values
    lat_mask = (lat_coords >= lat1) & (lat_coords <= lat2)
    
    # Применяем обрезку
    cropped = dataset.isel(
        longitude=lon_mask,
        latitude=lat_mask
    )
    return cropped

def calculate_terrain_attributes(dem_path, attributes, return_wgs84=True, crop_to_bounds=True,**kwargs):
    """Рассчитать несколько топографических атрибутов с использованием xdem"""
    # Создаем копию attributes, чтобы не изменять оригинальный список
    attributes = attributes.copy()
    
    # Читаем исходные границы ИЗ TIFF ФАЙЛА
    original_bounds = None
    try:
        with rasterio.open(dem_path) as src:
            tags = src.tags()
            if all(k in tags for k in ['original_lon1', 'original_lat1', 'original_lon2', 'original_lat2']):
                original_bounds = {
                    'lon1': float(tags['original_lon1']),
                    'lat1': float(tags['original_lat1']),
                    'lon2': float(tags['original_lon2']),
                    'lat2': float(tags['original_lat2'])
                }
            else:
                print(f"Теги границ НЕ найдены в TIFF.")
    except Exception as e:
        print(f"Не удалось загрузить исходные границы: {e}")
    
    # Создаем DEM объект
    dem = xdem.DEM(dem_path, vcrs="WGS84")
    print('Shape of DEM', dem.shape)
    print('Coordinate system before reprojection', dem.vcrs)
    
    # Если в dem одна точка, делаем репроекцию по координатам этой точки
    if dem.shape == (1, 1):
        print("ПРЕДУПРЕЖДЕНИЕ: ЦМР содержит только одну точку.")
        print("Невозможно рассчитать показатели рельефа (требуются соседние пиксели).")
        print("Возвращается только высота (elevation).\n")
        
        # Получаем координаты точки (уже в WGS84)
        lon = float(dem.bounds.left)
        lat = float(dem.bounds.bottom)
        elevation = float(dem.data[0, 0])
        
        # Создаём простой Dataset
        result = xr.Dataset(
            data_vars={
                'elevation': (['latitude', 'longitude'], [[elevation]])
            },
            coords={
                'longitude': [lon],
                'latitude': [lat]
            }
        )
        
        # Добавляем метаданные
        result.coords['longitude'].attrs = {
            'long_name': 'Longitude',
            'units': 'degrees_east',
            'standard_name': 'longitude',
            'axis': 'X'
        }
        result.coords['latitude'].attrs = {
            'long_name': 'Latitude',
            'units': 'degrees_north',
            'standard_name': 'latitude',
            'axis': 'Y'
        }
        
        result.attrs["resolution_m"] = None
        result.attrs["coordinate_system"] = "EPSG:4326 (WGS84)"
        result.attrs["warning"] = "Single point - terrain attributes cannot be calculated"
        result.attrs["bounds"] = {
            "lon_min": lon,
            "lon_max": lon,
            "lat_min": lat,
            "lat_max": lat
        }
        
        print(f"Координаты точки: lat={lat:.6f}°, lon={lon:.6f}°")
        print(f"Высота: {elevation:.2f} м")
        
        return result
    
    else:
        # Получаем координаты центра DEM
        center_lat = (dem.bounds.top + dem.bounds.bottom) / 2
        center_lon = (dem.bounds.left + dem.bounds.right) / 2
        # Получаем UTM CRS на основе координат центра DEM
        target_crs = get_utm_crs(center_lat, center_lon)
        print("Coordinate system after reprojection", target_crs)
    # Перепроекция DEM на целевой CRS(coordinate reference system)
    # ЕСЛИ НЕ СДЕЛАТЬ ПЕРЕПРОЕКЦИЮ, то считаться будет плохо
    # В примере перепроекция сделана на EPSG:32637 (это для подмосковья)
    # CRS выбирается в зависимости от региона
    reprojected_dem = dem.reproject(crs=target_crs, res=30)
    # Считаем все атрибуты
    attribute_arrays = reprojected_dem.get_terrain_attribute(attributes, **kwargs)
    if not isinstance(attribute_arrays, list):
        attribute_arrays = [attribute_arrays]

    # Преобразуем результаты в xarray.DataArray.
    # В зависимости от версии xdem/geoutils, get_terrain_attribute может вернуть
    # либо Raster-подобные объекты с `.to_xarray()`, либо numpy/masked arrays.
    base_da = reprojected_dem.to_xarray()
    attribute_xarrays = []
    for arr in attribute_arrays:
        if hasattr(arr, "to_xarray"):
            attribute_xarrays.append(arr.to_xarray())
        else:
            data = np.ma.filled(arr, np.nan) if np.ma.isMaskedArray(arr) else np.asarray(arr)
            attribute_xarrays.append(
                xr.DataArray(
                    data,
                    coords=base_da.coords,
                    dims=base_da.dims,
                )
            )
    # Добавляем reprojected DEM в список атрибутов (первым)
    attribute_xarrays.insert(0, reprojected_dem.to_xarray())
    attributes.insert(0, "reprojected_dem")
    # Объединим xarray DataArrays в один xarray.Dataset
    combined_xarray = combine_xarrays(attribute_xarrays, attributes)
    combined_xarray.attrs["resolution_m"] = 30
    combined_xarray.attrs["coordinate_system"] = str(target_crs)
    # Сохраняем объединенный xarray на указанный путь
    if return_wgs84:
        # Преобразователь UTM -> WGS84
        transformer = Transformer.from_crs(
            target_crs,      # UTM
            "EPSG:4326",     # WGS84
            always_xy=True
        )
        # Определяем имена координатных измерений
        dims = list(combined_xarray.sizes.keys())
        if len(dims) < 2:
            raise ValueError(f"Dataset должен иметь хотя бы 2 измерения, найдено: {dims}")
        
        # Проверяем, есть ли уже latitude/longitude в координатах
        if 'latitude' in combined_xarray.coords and 'longitude' in combined_xarray.coords:
            # Получаем UTM координаты из текущих latitude/longitude
            lat_dim, lon_dim = dims[0], dims[1]
            y_utm = combined_xarray.coords[lat_dim].values
            x_utm = combined_xarray.coords[lon_dim].values
        else:
            # Ищем x/y координаты
            x_dim = None
            y_dim = None
            for dim in dims:
                dim_lower = str(dim).lower()
                if 'x' in dim_lower or 'lon' in dim_lower or 'east' in dim_lower:
                    x_dim = dim
                elif 'y' in dim_lower or 'lat' in dim_lower or 'north' in dim_lower:
                    y_dim = dim
            
            # Если не нашли, берём первые два
            if x_dim is None or y_dim is None:
                y_dim, x_dim = dims[0], dims[1]
                print(f"Используются измерения по умолчанию: y={y_dim}, x={x_dim}")
            
            y_utm = combined_xarray.coords[y_dim].values
            x_utm = combined_xarray.coords[x_dim].values
        
        # Создаём сетку координат UTM
        x_grid_utm, y_grid_utm = np.meshgrid(x_utm, y_utm)
        
        # Преобразуем в lat/lon (WGS84)
        lon_grid, lat_grid = transformer.transform(x_grid_utm, y_grid_utm)
        
        # Получаем одномерные массивы lat/lon (из центров пикселей)
        # Берём средние значения по строкам/столбцам
        lon_1d = lon_grid[0, :]  # первая строка (все столбцы)
        lat_1d = lat_grid[:, 0]  # первый столбец (все строки)
        
        # ЗАМЕНЯЕМ координаты: удаляем старые UTM, добавляем новые WGS84
        # Сначала переименовываем измерения если нужно
        rename_dict = {}
        if dims[0] != 'latitude':
            rename_dict[dims[0]] = 'latitude'
        if dims[1] != 'longitude':
            rename_dict[dims[1]] = 'longitude'
        
        if rename_dict:
            combined_xarray = combined_xarray.rename(rename_dict)
            print(f"Переименованы измерения: {rename_dict}")
        
        # Удаляем старые координаты (если есть)
        coords_to_drop = []
        for coord in combined_xarray.coords:
            if coord not in ['latitude', 'longitude',]:
                coords_to_drop.append(coord)
        if coords_to_drop:
            combined_xarray = combined_xarray.drop_vars(coords_to_drop)
            print(f"Удалены старые координаты: {coords_to_drop}")
        
        # ЗАМЕНЯЕМ координаты на WGS84
        combined_xarray = combined_xarray.assign_coords({
            'longitude': lon_1d,
            'latitude': lat_1d
        })
        
        # Добавляем метаданные
        combined_xarray.coords['longitude'].attrs = {
            'long_name': 'Longitude',
            'units': 'degrees_east',
            'standard_name': 'longitude',
            'axis': 'X'
        }
        combined_xarray.coords['latitude'].attrs = {
            'long_name': 'Latitude',
            'units': 'degrees_north',
            'standard_name': 'latitude',
            'axis': 'Y'
        }
        
        # Обновляем CRS и transform для WGS84
        wgs84_transform = from_bounds(
            lon_grid.min(), lat_grid.min(),
            lon_grid.max(), lat_grid.max(),
            combined_xarray.sizes['longitude'],
            combined_xarray.sizes['latitude']
        )
        
        combined_xarray.rio.write_crs("EPSG:4326", inplace=True)
        combined_xarray.rio.write_transform(wgs84_transform, inplace=True)
        
        # Сохраняем границы в атрибутах
        combined_xarray.attrs["bounds"] = {
            "lon_min": float(lon_grid.min()),
            "lon_max": float(lon_grid.max()),
            "lat_min": float(lat_grid.min()),
            "lat_max": float(lat_grid.max())
        }
        combined_xarray.attrs["coordinate_system"] = "EPSG:4326 (WGS84)"
        combined_xarray.attrs["original_utm_crs"] = str(target_crs)
        # ОБРЕЗКА до исходных границ
        if crop_to_bounds and original_bounds is not None:
            print(f"\nПрименяется обрезка до исходных границ...")
            combined_xarray = crop_to_original_bounds(combined_xarray, original_bounds)
        else:
            if crop_to_bounds and original_bounds is None:
                print("Обрезка запрошена, но исходные границы не найдены. Пропускается.")
        
    
    return combined_xarray

# Backward-compatible re-exports: legacy imports from src.calculations continue to work.
try:
    from .denoise import (
        denoise_dem,
        denoise_dem_bilateral,
        denoise_dem_gaussian,
        denoise_dem_wbt,
    )
except ImportError:  # pragma: no cover
    from src.denoise import (
        denoise_dem,
        denoise_dem_bilateral,
        denoise_dem_gaussian,
        denoise_dem_wbt,
    )
