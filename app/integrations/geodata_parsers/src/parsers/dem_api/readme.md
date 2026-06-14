**НУЖНО СОЗДАТЬ СВОЙ ПРОЕКТ В GOOGLE CLOUD. ЗАТЕМ В run.py указать его в initialize_gee(project=<ваш_проект>)**

**ИНСТРУКЦИЯ КАК СОЗДАТЬ ПРОЕКТ:**

1. Подготовка в Google Cloud (GCP)
- Откройте [Google Cloud Console](https://console.cloud.google.com/).

- Создайте новый проект: Select a project (сверху слева) -> New Project. Дайте ему имя и скопируйте Project ID (он понадобится позже).

- Перейдите в APIs & Services -> Library.

- Введите в поиске Earth Engine API, откройте его и нажмите Enable (Включить).

2. Регистрация в Google Earth Engine
GEE теперь жестко привязан к проектам Google Cloud, поэтому регистрация проходит через привязку.

- Перейдите на [страницу регистрации Earth Engine](https://code.earthengine.google.com/register).

- Авторизуйтесь под своим Google-аккаунтом.

- Выберите Register a Noncommercial / Commercial Cloud project (в зависимости от ваших целей, для разработки обычно выбирают Unpaid/Noncommercial).

- Выберите Choose an existing Google Cloud Project и укажите Project ID, который вы создали на шаге 1.

- Подтвердите регистрацию.

**КОНЕЦ ИНСТРУКЦИИ**

## Описание
Библиотека для расчёта различных показателей, характеризующих рельеф. 

Данные о высоте (DEM) загружаются из Google Earth Engine (по API) и сохраняются локально для заданной области. Показатели рельефа рассчитываются с помощью xdem.

Данные хранятся в float16.

Пространственное разрешение = 30 метров

Данные о высоте собирались с 2010 по 2015 годы. Временного измерения у данных нет.

Функция запуска - `run.py`

Список показателей, которые можно рассчитать с помощью данной библиотеки:

- DEM (ЦМР, высота над уровнем моря)
- slope (Уклон)
- hillshade (Теневой рельеф)
- aspect (Азимут, направление склона)
- curvature (Кривизна)
- planform_curvature (Плановая кривизна)
- profile_curvature (Профильная кривизна)
- maximum_curvature (Максимальная кривизна)
- topographic_position_index (Индекс топографической позиции)
- terrain_ruggedness_index (Индекс шероховатости рельефа)
- roughness (Шероховатость рельефа)
- rugosity (Ругозность)

## Установка

### 1. Перейдите в директорию модуля
```bash
cd GeodataParsers/src/parsers/dem_api
```

### 2. Установите зависимости

**Вариант A: Установка только зависимостей**
```bash
pip install -r requirements.txt
```

**Вариант B: Установка в режиме разработки** (рекомендуется для разработки)
```bash
pip install -e .
```

### 3. Авторизация в Google Earth Engine

Перед использованием необходимо авторизоваться в Google Earth Engine:

```bash
earthengine authenticate
```

1. Войдите в свой Google-аккаунт
2. Скопируйте предоставленный токен
3. Вставьте токен в терминал

## Использование

### Базовое использование

```python
from src.parsers.dem_api.src.run import run

# Укажите путь к GeoJSON файлу с областью интереса
geojson_path = 'path/to/your/area.geojson'

# Рассчитать terrain features
dataset = run(geojson_path)

# dataset - это xarray.Dataset с координатами latitude, longitude
print(dataset)
```

### Запуск из командной строки

```bash
cd GeodataParsers/src/parsers/dem_api
python src/run.py path/to/area.geojson
```

**Важно**: Команды нужно запускать из директории `dem_api`, так как пути в коде относительные.

## Примеры

Примеры использования представлены в директории `examples/`:

1. **example_usage.ipynb** - Базовый пример загрузки DEM и расчёта features
2. **generate_plots.ipynb** - Визуализация всех terrain features

## Дополнительные инструменты

### Фильтры сглаживания DEM

Модуль включает 4 фильтра для сглаживания DEM (удаление шума):
- **Gaussian** - быстрое, агрессивное сглаживание
- **Bilateral** - сохранение краёв, минимальное изменение пиков
- **Feature-preserving** - адаптивное сглаживание с сохранением рельефа
- **Wavelet** (`method='wavelet'` в `denoise_dem_wbt`) - вейвлет-денойзинг с параметрами `wavelet_name`, `wavelet_level`, `wavelet_threshold_mode`

Подробнее: `src/denoise.py` (функции `denoise_dem_*`)

## Ответственный за модуль
@cnstnk

