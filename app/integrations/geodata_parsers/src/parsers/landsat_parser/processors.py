import logging
import re
import datetime
from typing import Any, Union

import ee
from dateutil.relativedelta import relativedelta

from .utils import Point, Polygon
from .constants import HLSL30_BANDS


logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)



class ImageProcessor:
    """
    ImageProcessor создает словарь вида dict[datetime, ee.ImageCollection]

    !!! ЗАМЕЧАНИЕ - ee.ImageCollection МОЖЕТ БЫТЬ ПУСТЫМ ДЛЯ ВСЕХ ЗНАЧЕНИЙ ДАТ
    """

    def __init__(self,
                 geojson_data: dict[str, Any],
                 day_advance: tuple[int] = (0, 1)):
        """
        day_advance - Поиск по дате нельзя осуществить только с одной датой,
        поэтому нужно смотреть на один день вперед для поиска
        (Смотреть по одной дате можно, но тогда должно быть идеальное совпадение дат,
        что практически невозможно)

        Args:
            geojson_data (dict[str, Any]): geojson
            day_advance (tuple[int], optional): На сколько дней назад/вперед
                надо будет смотреть для поиска по подходящим датам.
                То есть у нас будет промежуток, где мы будем искать изображения,
                начиная от day_advance[0] и заканчивая day_advance[1].

             Если (-1, 1), то мы смотрим на один день назад и на один день вперед.
             Или (-5, 5), то мы смотрим на пять дней назад и на пять дней вперед.
             Defaults to (0, 1).
        """
        self.geojson = geojson_data

        # Поиск по дате нельзя осуществить только с одной датой, поэтому
        # нужно смотреть на один день вперед для поиска
        self.day_advance = day_advance
        self.collection = 'NASA/HLS/HLSL30/v002'

        logger.info("ImageProcessor инициализирован.")
        logger.debug("day_advance: %s", self.day_advance)
        logger.debug("geojson_data: %s", self.geojson)

    def _parse_iso_duration(self, duration_str: str) -> relativedelta:
        """
        Парсинг шага по времени из geojson

        Args:
            duration_str (str): Шаг по времени

        Raises:
            ValueError: Неверный формат шага

        Returns:
            relativedelta: шаг про времени
        """
        logger.info("Парсинг ISO-duration: %s", duration_str)

        try:
            if not duration_str.startswith('P'):
                logger.error("Неправильный формат ISO-duration.")
                raise ValueError(f"Invalid duration format: {duration_str}")

            duration_str = duration_str[1:]  # Remove 'P'
            date_part, time_part = duration_str.split('T', 1) if 'T' in duration_str \
                                   else (duration_str, None)

            # Разбор компонентов даты (Y, M, D)
            date_components = {'Y': 0, 'M': 0, 'D': 0}
            if date_part:
                matches = re.findall(r'(\d+)([YMD])', date_part)
                for value, designator in matches:
                    date_components[designator] += int(value)

            # Разбор компонентов времени (H, M, S)
            time_components = {'H': 0, 'M': 0, 'S': 0}
            if time_part:
                matches = re.findall(r'(\d+)([HMS])', time_part)
                for value, designator in matches:
                    time_components[designator] += int(value)

            delta = relativedelta(**{
                'years': date_components['Y'],
                'months': date_components['M'],
                'days': date_components['D'],
                'hours': time_components['H'],
                'minutes': time_components['M'],
                'seconds': time_components['S'],
            })

            logger.debug("Результат парсинга длительности: %s", delta)
            return delta
        except Exception as e:
            logger.exception("Ошибка при парсинге ISO-duration")
            raise e

    def _parse_date(self, date_str: str) -> datetime.datetime:
        """
        Парсинг даты из строки в формате ISO.

        Args:
            date_str (str): Дата в формате ISO (например, '2023-01-01' или '2023-01-01T12:00:00').

        Returns:
            datetime.datetime: Объект datetime, представляющий дату и время.
                Если время не указано, будет установлено в полночь.
        """
        logger.info("Парсинг даты: %s", date_str)

        try:
            parsed_date = datetime.datetime.fromisoformat(date_str)
            logger.debug("Результат парсинга: %s", parsed_date)
            return parsed_date
        except Exception as e:
            logger.exception("Ошибка при парсинге даты: %s", date_str)
            raise e

    def _create_time_period(self,
                            first_date: datetime.date,
                            last_date: datetime.date,
                            step_date: relativedelta) -> list[datetime.date]:
        """
        Создание списка дат

        Args:
            first_date (datetime.date): первая дата
            last_date (datetime.date): последняя дата
            step_date (relativedelta): шаг по времени

        Returns:
            list[datetime.date]: список дат
        """
        logger.info("Создание периода: %s — %s, шаг: %s",
                    first_date, last_date, step_date)

        try:
            time_period_list = []

            # Обход дат
            current = first_date
            while current <= last_date:
                time_period_list.append(current)
                current += step_date

            logger.debug("Сформирован список дат: %s", time_period_list)
            return time_period_list
        except Exception as e:
            logger.exception("Ошибка при создании периода времени")
            raise e

    def _get_date(self) -> list[datetime.datetime]:
        """
        Получение дат из geojson с их последующей обработкой.

        Returns:
            list[datetime.datetime]: Список объектов datetime,
                соответствующих датам/временам из свойства 'time' geojson.
        """
        logger.info("Получение списка дат из geojson.")

        try:
            time_data = self.geojson.get('properties').get('time')

            # Проверка, если одна дата
            if len(time_data) == 1:
                first_date = self._parse_date(time_data[0])
                time_list = [first_date]

            # Проверка, если список дат
            else:
                first_date = self._parse_date(time_data[0])
                last_date = self._parse_date(time_data[1])
                time_step = self._parse_iso_duration(time_data[2])

                time_list = self._create_time_period(first_date,
                                                    last_date,
                                                    time_step)

            logger.debug("Список дат: %s", time_list)
            return time_list
        except Exception as e:
            logger.exception("Ошибка при получении дат")
            raise e

    def _get_coordinates(self) -> Union[Point, Polygon]:
        """
        Получение необходимых координат

        Returns:
            Union[Point, Polygon]: Точка или полигон для фильтрации Landsat Collection
        """
        logger.info("Получение координат из geojson.")

        try:
            coords = self.geojson.get('geometry')
            logger.debug("Координаты: %s", coords)
            return coords
        except Exception as e:
            logger.exception("Ошибка при получении координат")
            raise e


    def filter_collection(self) -> dict[datetime.datetime, ee.ImageCollection]:
        """
        Фильтрация Landsat collection с возвращением словаря вида
        {datetime.datetime: ee.ImageCollection}.

        Проверяет, что не все ImageCollection пустые.

        Returns:
            dict[datetime.datetime, ee.ImageCollection]: Словарь,
                где ключ — дата/время (объект datetime), значение —
                отфильтрованная ImageCollection для этой даты.
        """
        logger.info("Фильтрация Landsat коллекции.")

        try:
            # Получение Полигона/Точки и дат/даты
            coordinate_list = self._get_coordinates()
            time_list = self._get_date()

            all_collections = {}

            for date in time_list:
                # Перевод из datetime в объект ee
                day_of_interest = ee.Date(date)

                collection = ee.ImageCollection(self.collection)\
                            .filterDate(day_of_interest.advance(self.day_advance[0],
                                                                'day'),
                                        day_of_interest.advance(self.day_advance[1],
                                                                'day'))\
                            .filterBounds(coordinate_list)

                all_collections[date] = collection
                logger.debug("Добавлена коллекция для %s", date)

            logger.info("Фильтрация завершена.")

            empty_check_list = []
            for _, collection in all_collections.items():
                empty_check_list.append(bool(collection.size().getInfo()))

            if not any(empty_check_list):
                logger.exception("Все элементы ee.ImageCollection пустые.")
                raise ValueError("Все элементы ee.ImageCollection пустые.")

            return all_collections
        except Exception as e:
            logger.exception("Ошибка при фильтрации коллекции для возвращения.")
            raise e


class MaskCollection:
    """Класс для маскирования облаков"""
    # Битовые значения Fmask (HLSL30) - только bits 1-5
    flag_bits = {
        'Cloud': 2,               # Bit 1
        'Adjacent': 4,            # Bit 2 (Adjacent to cloud/shadow)
        'Cloud Shadow': 8,        # Bit 3
        'Snow/Ice': 16,           # Bit 4
        'Water': 32               # Bit 5
    }

    def __init__(self,
                 collection_dict: dict[str, ee.ImageCollection],
                 flag_list: list[str] | None = None
        ):
        """
        Инициализация объекта для маскирования облаков.

        Args:
            collection_dict (dict[str, ee.ImageCollection]): Словарь,
                где ключ — дата (строка), значение — коллекция изображений
                для этой даты.
            flag_list (list[str], optional): Список флагов для создания масок.
                Допустимые значения:
                - 'Cloud'
                - 'Adjacent' (область, прилегающая к cloud/shadow)
                - 'Cloud Shadow'
                - 'Snow/Ice'
                - 'Water'
                Defaults to ['Cloud'].
        """
        self.collection_dict = collection_dict
        if flag_list is None:
            self.flag_list = ['Cloud']
        else:
            self.flag_list = flag_list

        self._validate_flag_list()

        logger.info(
            "Инициализация MaskCollection: "
            "flags=%s",
            flag_list
        )
    
    def _validate_flag_list(self) -> None:
        """Проверяет корректность списка флагов.

        Raises:
            ValueError: Если хотя бы один флаг в списке 
                не найден в self.flag_bits.
        """
        logger.info("Проверка флагов (_validate_flag_list) для HLSL30")
        for flag in self.flag_list:
            if flag not in self.flag_bits:
                logger.error("Недопустимый флаг: %s", flag)
                raise ValueError(f"Invalid flag: {flag}. "
                                f"Valid flags: {list(self.flag_bits.keys())}")

    def _multi_band_custom_fmask(
            self,
            image: ee.Image,
            flag_list: list[str]
        ):
        """
        Создает multi-band маску, где каждый канал соответствует отдельному QA-флагу
        для коллекции HLSL30.

        Args:
            image (ee.Image): Входное изображение, содержащее band 'Fmask' (HLSL30)
            flag_list (list[str]): Список названий флагов для
                                извлечения в виде отдельных bands

        Raises:
            ValueError: Неправильные флаги

        Returns:
            ee.Image: Multi-band изображение-маска с одним band на флаг
        """
        logger.info("Создание маски с несколькими каналами "
        "(_multi_band_custom_fmask) для HLSL30")

        # Битовые значения Fmask (HLSL30) - только bits 1-5
        flag_bits = {
            'Cloud': 2,               # Bit 1
            'Adjacent': 4,            # Bit 2 (Adjacent to cloud/shadow)
            'Cloud Shadow': 8,        # Bit 3
            'Snow/Ice': 16,           # Bit 4
            'Water': 32               # Bit 5
        }

        # Проверка, что все флаги действительны
        for flag in flag_list:
            if flag not in flag_bits:
                logger.error("Недопустимый флаг: %s", flag)
                raise ValueError(f"Invalid flag: {flag}. "
                                f"Valid flags: {list(flag_bits.keys())}")

        try:
            # Получение Fmask band и native projection (B4 вместо SR_B4)
            qa = image.select('Fmask')
            native_proj = image.select('B4').projection()

            # Список масок вида list[ee.Image]
            mask_bands = []

            for flag in flag_list:
                flag_name = flag.replace(" ", "_").replace("/", "_")
                
                if flag == 'Fill':
                    # Fill не имеет бита в Fmask, создаём пустую маску
                    mask = ee.Image.constant(0).reproject(crs=native_proj.crs(),
                                                        scale=native_proj.nominalScale())
                    mask = mask.clip(image.geometry()).rename(f'{flag_name}_mask')
                else:
                    bit_val = flag_bits[flag]
                    assigned_val = 1

                    # Создание маски и обеспечение правильной проекции
                    mask = ee.Image.constant(0).reproject(crs=native_proj.crs(),
                                                        scale=native_proj.nominalScale())
                    mask = mask.clip(image.geometry())

                    # Создание маски с переименованием
                    mask = mask.where(qa.bitwiseAnd(bit_val).neq(0),
                                    assigned_val).rename(f'{flag_name}_mask')

                logger.debug("Создан канал для флага: %s", flag_name)
                mask_bands.append(mask)

            # ee.Image.cat объединяет list[ee.Image] в одно изображение
            return ee.Image.cat(mask_bands)
        except Exception as e:
            logger.exception("Ошибка при создании multiband маски HLSL30.")
            raise e

    def _add_new_band(self,
                      image: ee.Image,
                      mask: ee.Image) -> ee.Image:
        """
        Добавление масок в изображение

        Args:
            image (ee.Image): Исходное изображение
            mask (ee.Image): Маска

        Returns:
            ee.Image: Новое изображение
        """
        logger.debug("Добавление маски в изображение")

        try:
            # Обеспечивает соответствие метаданных маски полосам RGB.
            mask = mask.setDefaultProjection(image.select('B4').projection())

            image_with_mask = image.addBands(mask,
                                            names=None,
                                            overwrite=True)
            return image_with_mask
        except Exception as e:
            logger.exception("Ошибка при добавлении масок на изображение.")
            raise e

    def _create_band_names(self) -> list[str]:
        """
        Создание списка имен

        Returns:
            list[str]: Список имен для bands
        """
        logger.info("Создание списка имен bands")

        # Если надо создать разные каналы (bands) для конечной маски
        new_band_names = [f'{mask_name.replace(" ", "_").replace("/", "_")}_mask'
                            for mask_name in self.flag_list]
        
        logger.info("Созданы имена bands: %s", new_band_names)        
        # Добавление оригинальных bands
        new_band_names += HLSL30_BANDS
        logger.info("Добавлены исходные bands: %s", new_band_names)
        return new_band_names

    def _process_image(self,
                       image: ee.Image) -> ee.Image:
        """
        Обработка одного изображения

        Args:
            image (ee.Image): Исходное изображение

        Returns:
            ee.Image: Обработанное изображение
                (маска с разными каналами для RGB и флагов)
        """
        logger.info("Обработка одного изображения")

        # Обработка разных флагов, как разных bands
        mask = self._multi_band_custom_fmask(image, self.flag_list)
        image_with_mask = self._add_new_band(image, mask)

        new_band_names = self._create_band_names()

        return image_with_mask.select(new_band_names)

    def _process_collection(self,
                            collection: ee.ImageCollection) -> ee.ImageCollection:
        """
        Обработка одной ee.ImageCollection

        Args:
            collection (ee.ImageCollection): Исходная ee.ImageCollection изображений

        Returns:
            ee.ImageCollection: Обработанная ee.ImageCollection
        """
        logger.info("Обработка одной коллекции изображений")

        return collection.map(self._process_image)

    def get_band_names(self) -> list[str]:
        """
        Получение названий bands (необходимо для xarray)

        Returns:
            list[str]: Список имен bands
        """
        logger.info("Получение имён выходных каналов")

        return self._create_band_names()

    def process(self) -> dict[str, ee.ImageCollection]:
        """
        Обработка словаря с ee.ImageCollection

        Returns:
            dict[str, ee.ImageCollection]: Обработанный словарь
        """
        logger.info("Начало обработки словаря с ee.ImageCollection")

        try:
            for date, collection in self.collection_dict.items():
                self.collection_dict[date] = self._process_collection(collection)
            logger.info("Обработка словаря с ee.ImageCollection завершена")
            return self.collection_dict
        except Exception as e:
            logger.exception("Ошибка при обработке словаря с ee.ImageCollection.")
            raise e
