import logging
import datetime
from typing import Any, Union

import ee
import numpy as np
import xarray
from shapely.geometry import shape
import xee

from .constants import HLSL30_BANDS


logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

class XarrayConverter:
    """
    Преобразует словарь с ee.ImageCollection в xarray.Dataset,
    применяя пространственную обрезку по геометрии из GeoJSON.
    Поддерживает обработку как прямоугольных областей, так и произвольных полигонов,
    а также создание статистик по маскам облаков.
    """
    VALID_FLAGS = [
        'Cloud_mask', 
        'Adjacent_mask', 'Cloud_Shadow_mask', 
        'Snow_Ice_mask', 'Water_mask'
    ]

    def __init__(self,
                collection_dict: dict[str, ee.ImageCollection],
                geojson: dict[str, Any],
                band_names: list[str],
                **kwargs):
        """
        Args:
            collection_dict (dict[str, ee.ImageCollection]): Словарь
                с обработанными ee.ImageCollection
            geojson (dict[str, Any]): geojson
            band_names (list[str]): Список bands, которые будут в xarray
            **kwargs:
                crs (str, optional): Координатная система. Defaults to 'EPSG:4326'.
                scale (float, optional): Масштаб в градусах. Defaults to 0.001.
        """
        crs = kwargs.get('crs', 'EPSG:4326')
        scale = kwargs.get('scale', 0.001)

        self.collection_dict = collection_dict
        self.geojson = geojson
        self.band_names = band_names
        self.crs = crs
        self.scale = scale

        # Понадобится, когда будет создаваться xarray
        # Используется, как исходная система координат для пустых xarray
        self.reference_ds_dim_values = None

    def _process_single_collection(self,
                                   collection: ee.ImageCollection,
                                   scale: float,
                                   target_date: datetime.date) -> xarray.Dataset:
        """
        Получение xarray из одной ee.ImageCollection

        Args:
            collection (ee.ImageCollection): Загрузка в xarray одной ee.ImageCollection
            scale (float): scale
            target_date (datetime.date): Дата для xarray

        Returns:
            xarray.Dataset: Датасет xarray с одной датой
        """
        logger.info("Получение xarray из одной ee.ImageCollection.")

        original_geometry = self.geojson['geometry']
        is_rectangle = self.geojson.get('properties').get('is_rectangle')
        shapely_geom = None # Необходимо, чтобы pylint не ругался

        if is_rectangle:
            bounds_geometry = original_geometry
        else:
            # Передается либо полигон произвольной формы, либо NULL (для точки)

            # Вычисление bounding box исходной геометрии
            bounds_geometry = original_geometry.bounds()

            # Преобразование исходной геометрии в многоугольник Shapely
            # Shapely polygon нужен, чтобы обрезать пиксели,
            # не входящие в исходный полигон
            original_geo_json = original_geometry.getInfo()

            # Преобразование в Shapely geometry
            shapely_geom = shape(original_geo_json)

        # Загрузка ImageCollection с использованием bounding box
        ds = xee.xarray.open_dataset(
            collection,
            engine='ee',
            crs='EPSG:4326',
            scale=scale,
            geometry=bounds_geometry
        )

        ds = ds.rename({"lon": "x", "lat": "y"})

        # Проверка, что набор данных имеет правильный CRS для rioxarray
        ds = ds.rio.write_crs("EPSG:4326")

        if not is_rectangle:
            # Клиппинг датасета по исходной геометрии,
            # установив внешние значения равными NaN
            clipped_ds = ds.rio.clip([shapely_geom], all_touched=True, drop=False)
        else:
            clipped_ds = ds

        clipped_ds = clipped_ds.rename({"x": "lon", "y": "lat"})

        # Координата spatial_ref добавляется функцией rioxarray
        # при вызове rio.write_crs()
        # для кодирования информации о системе координат (CRS)
        clipped_ds = clipped_ds.drop_vars("spatial_ref", errors="ignore")

        # Обработка нескольких временных координат - выбор первой и её замена
        if len(ds.time) > 1:
            clipped_ds = clipped_ds.isel(time=0).expand_dims("time")

        # Переименование time coordinate в target_date
        clipped_ds = clipped_ds.assign_coords(time=[target_date])

        clipped_ds = clipped_ds.transpose('time', 'lon', 'lat')
        return clipped_ds

    def _concat_xarrays(self,
                        first_ds: xarray.Dataset,
                        second_ds: xarray.Dataset) -> xarray.Dataset:
        """
        Объединение xarray Datasets

        Args:
            first_ds (xarray.Dataset): Первый dataset
            second_ds (xarray.Dataset): Второй dataset

        Returns:
            xarray.Dataset: Объединенный dataset
        """
        logger.info("Объединение xarray Datasets.")
        return xarray.concat([first_ds, second_ds], dim='time')

    def _create_band_dict(self,
                          lon: Union[np.ndarray, list],
                          lat: Union[np.ndarray, list],
                          fill_value: Union[int, float, None] = None,
                          dtype: Union[int, float] = np.float32) -> dict[str, tuple]:
        """
        Создание словаря для xarray.Dataset

        Args:
            lon (Union[np.ndarray, list]): longitude (долгота)
            lat (Union[np.ndarray, list]): latitude (широта)
            fill_value (Union[int, float, np.nan], optional): Значение
                для заполнения пустых значений. Defaults to np.nan.
            dtype (Union[int, float], optional): Тип числа заполнения.
                Defaults to np.float32.

        Returns:
            dict[str, tuple]: Словарь для xarray.Dataset
        """

        if fill_value is None:
            fill_value = np.nan
        logger.info("Создание словаря для xarray.Dataset.")
        band_dict = {
            band: (
                ["time", "lat", "lon"],
                np.full((1, len(lat), len(lon)), fill_value, dtype=dtype)
                )
            for band in self.band_names
            }
        return band_dict

    def _create_empty_xarray(self,
                             date: datetime.date) -> xarray.Dataset:
        """
        Создание пустого xarray.Dataset,
        если не было найдено подходящих изображений после обработки ee.ImageCollection

        Args:
            date (datetime.date): Дата

        Returns:
            xarray.Dataset: Пустой датасет
        """
        logger.info("Создание пустого xarray.Dataset, "
                    "так как не было найдено подходящих "
                    "изображений после обработки ee.ImageCollection.")
        new_time = [date]

        # Получение значений lon, lat из существующего xarray.Dataset
        lon = self.reference_ds_dim_values['lon']
        lat = self.reference_ds_dim_values['lat']

        # Создание датасета с np.nan
        new_ds = xarray.Dataset(
            data_vars=self._create_band_dict(lon, lat),
            coords={
                "time": new_time,
                "lon": lon,
                "lat": lat
            }
        )
        return new_ds.transpose('time', 'lon', 'lat')

    def _create_reference_empty_xarray(self,
                                       target_date: datetime.date) -> xarray.Dataset:
        """
        Функция создает xarray с искусственно созданной сеткой координат.
        Если не была найдена ни одна существующая image collection с
        length больше 0, то нам необходимо создать сетку самостоятельно.

        Args:
            target_date (datetime.date): Дата

        Returns:
            xarray.Dataset: Пустой датасет
        """
        logger.info("Создание пустого xarray.")
        original_geometry = self.geojson['geometry']

        bounds = original_geometry.bounds().getInfo()["coordinates"][0]

        lons = [c[0] for c in bounds]
        lats = [c[1] for c in bounds]

        x_coords = np.arange(min(lons) + self.scale/2, max(lons), self.scale)
        y_coords = np.arange(min(lats) + self.scale/2, max(lats), self.scale)

        # Если у нас точка, то мы создаем x_coords и y_coords
        # с одним элементом
        if len(x_coords) == 0 and len(y_coords) == 0:
            x_coords = [min(lons)]
            y_coords = [min(lats)]

        new_ds = xarray.Dataset(
            data_vars=self._create_band_dict(x_coords, y_coords),
            coords={
                "time": [target_date],
                "lon": x_coords,
                "lat": y_coords,
            }
        )
        return new_ds.transpose('time', 'lon', 'lat')

    @staticmethod
    def _create_xarray_statistics(
        xr_dataset: xarray.Dataset,
        band_name: str) -> xarray.Dataset:
        """
        Метод создания статистики по band
        Args:
            xr_dataset (xarray.Dataset): Датасет для статистики
            band_name (str): Band для извлечения статистики

        Returns:
            xarray.Dataset: Новый датасет со статистикой
        """
        logger.info("Создание статистики для band.")
        if band_name not in xr_dataset.data_vars:
            logger.error("Отсутствует band в xr_dataset.")
            raise KeyError(f"The following required bands are missing: {band_name}")

        mask = xr_dataset[band_name]
        free = (mask == 0).sum(dim=['lat', 'lon'])
        filled = (mask == 1).sum(dim=['lat', 'lon'])
        invalid = (mask == 255).sum(dim=['lat', 'lon'])

        result_ds = xarray.Dataset({
            'free': free,
            'filled': filled,
            'nan': invalid
        })
        return result_ds

    def _validate_process_to_xarray_params(
            self,
            how: str,
            band_name: str
        ) -> None:
        """
        Проверка корректности how и band_name

        Args:
            how (str):  stats - возвращает статистику заполненности облаками
                                по дате без пространственных координат
                        full - возращает маску по координатам
                        both - возвращает full и stats
            band_name (str): Выбор band для возврата статистики
        """
        if how not in ["stats", "full", "both"]:
            logger.error("Неправильный параметр how.")
            raise ValueError(f"Invalid parameter how='{how}'"
            "Allowed values: 'stats', 'full', 'both'")

        if how != "full" and not band_name:
            logger.error("Отсутствует band_name с how='stats' or 'both'.")
            raise ValueError("band_name must be not None with how='stats' or 'both'")

        if band_name and band_name not in self.VALID_FLAGS:
            logger.error("band_name должен являться "
                         "одним из следующих флагов: %s", self.VALID_FLAGS)
            raise ValueError(f"band_name должен быть одним из: {self.VALID_FLAGS}")

        is_rect_bool = self.geojson.get('properties').get('is_rectangle')

        if is_rect_bool is None and how != "full":
            logger.error("Для Point статистика не может быть возвращена.")
            raise ValueError("Cannot return statistics for Point. Choose how='full'")

    def _build_full_dataset(self) -> xarray.Dataset:
        """
        Строит xarray.Dataset из коллекций Earth Engine,
        обрабатывая пустые и непустые даты.
        Учитывает порядок дат и корректно объединяет датасеты.

        Returns:
            xarray.Dataset: Объединённый датасет, содержащий данные по всем датам.
        """
        # Очередь пустых дат, которые нужно будет добавить в начало,
        # если до этого не было непустых коллекций
        empty_dates = []
        full_ds = None

        for date, collection in self.collection_dict.items():
            logger.info("Обход по дате %s.", date)

            # Проверка, если обработанная ee.ImageCollection пустая
            if collection.size().getInfo() == 0:
                # Если full_ds ещё не начат, сохраняем дату как "пустую",
                # чтобы добавить позже
                if full_ds is None:
                    empty_dates.append(date)
                else:
                    # Если уже есть значения в full_ds,
                    # то создаем и добавляем пустой xarray.Dataset
                    empty_ds = self._create_empty_xarray(date)
                    full_ds = self._concat_xarrays(full_ds, empty_ds)
            else:
                # Обработка непустой коллекции
                full_ds = self._handle_non_empty_collection(
                    collection,
                    full_ds,
                    empty_dates,
                    date
                )

        # После цикла: если остались пустые даты (например, все коллекции были пустые),
        # добавляем их в full_ds
        for date in empty_dates:
            if full_ds is None:
                # Если full_ds всё ещё None, создаём эталонный пустой датасет
                empty_ds = self._create_reference_empty_xarray(date)
                full_ds = empty_ds
                # Устанавливаем эталонные координаты из пустого датасета
                self.reference_ds_dim_values = {
                    'lon': empty_ds['lon'],
                    'lat': empty_ds['lat']
                }
            else:
                # Иначе просто добавляем пустой датасет
                empty_ds = self._create_empty_xarray(date)
                full_ds = self._concat_xarrays(full_ds, empty_ds)

        return full_ds

    def _handle_non_empty_collection(
            self,
            collection,
            full_ds,
            empty_dates,
            date
        ):
        """
        Обрабатывает непустую коллекцию Earth Engine
        и добавляет её к существующему датасету.

        Args:
            collection (ee.ImageCollection): Непустая коллекция для обработки.
            full_ds (xarray.Dataset or None): Текущий датасет,
                к которому добавляется коллекция.
            empty_dates (list[str]): Список дат, для которых коллекции были пустыми.

        Returns:
            xarray.Dataset: Обновлённый датасет после добавления текущей коллекции.
        """
        existing_ds = self._process_single_collection(
            collection,
            self.scale,
            target_date=date
        )

        # Создание сетки координат, которую будут копировать пустые xarray.Dataset
        self.reference_ds_dim_values = {
            'lon': existing_ds['lon'],
            'lat': existing_ds['lat']
        }

        # Проверка, добавлены ли какие-то xarray.Datasets (пустые и непустые) в full_ds
        if full_ds is None:
            # Проверка, нужно ли сначала добавить пустые датасеты из очереди
            if len(empty_dates) > 0:
                full_ds = self._add_empty_datasets_before_first_existing(empty_dates)
                # Добавление существующего датасета ко всем
                full_ds = self._concat_xarrays(full_ds, existing_ds)
            else:
                # Если это первый датасет, то добавляем его как первый
                full_ds = existing_ds
        else:
            # Если уже есть датасеты в full_ds, то объединяем
            full_ds = self._concat_xarrays(full_ds, existing_ds)

        return full_ds

    def _add_empty_datasets_before_first_existing(self, empty_dates):
        """
        Добавляет пустые датасеты в начало объединённого датасета.

        Args:
            empty_dates (list[str]): Список дат,
                для которых нужно создать пустые датасеты.

        Returns:
            xarray.Dataset: Датасет, состоящий из пустых датасетов,
                объединённых по порядку.
        """
        full_ds = None
        for date in empty_dates:
            empty_ds = self._create_empty_xarray(date)
            # Добавление первого датасета
            if full_ds is None:
                full_ds = empty_ds
            else:
                # Добавление оставшихся датасетов
                full_ds = self._concat_xarrays(full_ds, empty_ds)
        return full_ds

    def _post_process_dataset(
            self,
            full_ds: xarray.Dataset
        ) -> xarray.Dataset:
        """
        Замена НЕ HLSL30_BANDS bands на np.uint8
        При этом сначала значения заполняются 255

        Args:
            ds (xarray.Dataset): Финальный датасет

        Returns:
            xarray.Dataset: Финальный датасет
        """

        exclude_list = HLSL30_BANDS

        for var_name in full_ds.data_vars:
            if var_name not in exclude_list:
                full_ds[var_name] = full_ds[var_name].fillna(255).astype(np.uint8)
        return full_ds

    def process_to_xarray(
            self,
            how: str="full",
            band_name: str=None
        ) -> xarray.Dataset | tuple[xarray.Dataset, xarray.Dataset]:
        """
        Преобразует коллекции Earth Engine в xarray.Dataset.

        Args:
            how (str): Режим возврата:
                - 'full'  – возвращает полный датасет с пространственными координатами.
                - 'stats' – возвращает только статистику по выбранному band
                            (количество пикселей с маской 0, 1 и 255).
                - 'both'  – возвращает кортеж (full_dataset, stats_dataset).
                По умолчанию 'full'.
            band_name (str, optional): Имя banda для расчёта статистики.
                Обязателен при how='stats' или 'both'. Допустимые значения:
                'Cloud_mask', 'Adjacent_mask', 'Cloud_Shadow_mask',
                'Snow_Ice_mask', 'Water_mask'.

        Returns:
            xarray.Dataset | tuple[xarray.Dataset, xarray.Dataset]:
                - При how='full' – xarray.Dataset с данными по всем датам.
                - При how='stats' – xarray.Dataset со статистикой.
                - При how='both'  – кортеж (full_dataset, stats_dataset).

        Примечания:
            - Если в geojson указан флаг `analyze_around_pixel = True`,
              метод немедленно возвращает статистику по 'Cloud_mask'
              (параметры how и band_name игнорируются).
            - Для точечной геометрии (`is_rectangle = None`) из результирующего
              датасета удаляются координаты 'lon' и 'lat'.
        """
        logger.info("Начало обработки ee.ImageCollection.")

        # self._validate_process_to_xarray_params(
        #     how=how,
        #     band_name=band_name
        # )

        is_rect_bool = self.geojson.get('properties').get('is_rectangle')
        additional_params = self.geojson.get("additional_params", False)
        analyze_around_pixel = additional_params.get("analyze_around_pixel") \
        if additional_params is not False else False

        full_ds = self._build_full_dataset()
        stats_ds = None # Необходимо, чтобы pylint не ругался

        full_ds = self._post_process_dataset(full_ds)

        if analyze_around_pixel is True:
            return self._create_xarray_statistics(full_ds, "Cloud_mask")

        if how != "full":
            stats_ds = self._create_xarray_statistics(full_ds, band_name)

        # Удаление lon и lat, если у нас Point (точка)
        if is_rect_bool is None:
            full_ds = full_ds.isel(lon=0, lat=0)
            full_ds = full_ds.drop_vars(['lon', 'lat'])

        if how == "stats":
            return stats_ds
        if how == "full":
            return full_ds
        return full_ds, stats_ds
