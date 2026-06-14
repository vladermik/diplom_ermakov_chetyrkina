"""
Файл для запуска парсера.
"""

import os

try:
    from .data_download import initialize_gee, download_dem
    from .calculations import calculate_terrain_attributes
    from .denoise import denoise_dem
except ImportError:  # pragma: no cover
    # Fallback for running as a script (e.g. `python src/run.py`) where
    # relative imports are not available.
    from src.data_download import initialize_gee, download_dem
    from src.calculations import calculate_terrain_attributes
    from src.denoise import denoise_dem

def run(
    geojson_path,
    apply_denoise=False,
    denoise_method="feature_preserving",
    denoise_kwargs=None,
):
    """
    Основная функция для запуска всего процесса.

    Принимает путь к GeoJSON файлу, опционально применяет denoise к DEM,
    затем считает атрибуты рельефа.
    """
    # Инициализируем GEE
    initialize_gee(project='projectomela')

    # Определим координаты и названия файлов
    dem_file_name = "srtm.tif"
    directory = "example_output"

    # Загрузим DEM из GEE (DEM сохранится в .tiff файл в директории directory)
    _ = download_dem(geojson_path, dem_file_name, directory)
    # Путь к DEM файлу
    dem_path = os.path.join(directory, dem_file_name)
    dem_for_terrain = dem_path

    if apply_denoise:
        denoise_kwargs = denoise_kwargs or {}
        denoised_name = f"{os.path.splitext(dem_file_name)[0]}_denoised.tif"
        denoised_path = os.path.join(directory, denoised_name)
        dem_for_terrain = denoise_dem(
            dem_path,
            output_path=denoised_path,
            method=denoise_method,
            **denoise_kwargs,
        )

    attributes = [
    'slope', 'hillshade', 'aspect', 'curvature', 'planform_curvature', 'profile_curvature',
    'maximum_curvature', 'topographic_position_index', 'terrain_ruggedness_index',
    'roughness', 'rugosity']

    # Получаем объект xarray.Dataset
    terrain_dataset = calculate_terrain_attributes(dem_for_terrain, attributes)

    return terrain_dataset

if __name__ == "__main__":
    # Путь к GeoJSON файлу
    JSON_PATH = "examples/sample.geojson"
    # Запускаем основную функцию
    terrain_dataset_example = run(JSON_PATH)
    print(terrain_dataset_example)
