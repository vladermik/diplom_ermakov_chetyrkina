import os
from datetime import timedelta
from airflow import DAG
from airflow.decorators import task

DAG_ID = "icesat2_canopy_height_parser"

execution_date = '{{ logical_date.in_tz("Europe/Moscow").date().strftime("%Y-%m-%d") }}'

default_args = {
    'owner': 'Tishchenko Ivan',
    'depends_on_past': False,
    'retries': 2,
    'retry_delay': timedelta(minutes=5)
}

FILE_TO_READ = '/tmp/input_geo.json'
FILE_TO_WRITE = '/tmp/output_data.nc'
EARTHDATA_USER = '{{ var.value.earthdata_user }}'
EARTHDATA_PASS = '{{ var.value.earthdata_pass }}'

with DAG(
    DAG_ID,
    description='Parser for ICESat-2 (ATL08) Canopy Height Data',
    default_args=default_args,
    schedule=None, # Запуск по триггеру (или расписанию)
    catchup=False
) as dag:

    @task.virtualenv(
        task_id="extract_icesat2_canopy_data",
        requirements=["pandas", "numpy", "icepyx", "h5py", "xarray", "shapely"]
    )
    def parse_icesat2_data(file_to_read: str, file_to_write: str, earthdata_user: str, earthdata_pass: str):
        import json
        import glob
        import shutil
        import os
        import h5py
        import numpy as np
        import pandas as pd
        import xarray as xr
        from shapely.geometry import shape
        import icepyx as ipx
        import warnings
        from pathlib import Path
        

        
        # 1. Чтение входного GeoJSON
        with open(file_to_read, 'r', encoding='utf-8') as f:
            geojson_data = json.load(f)
            
        feature = geojson_data['features'][0]
        geom = shape(feature['geometry'])
        props = feature.get('properties', {})
        
        # Получаем Bounding Box[min_lon, min_lat, max_lon, max_lat]
        bbox = list(geom.bounds) 
        
        # Получаем временной промежуток из GeoJSON
        time_prop = props.get('time')
        print(time_prop)
        if not time_prop or not isinstance(time_prop, list) or len(time_prop) < 2:
            raise ValueError("Для ICESat-2 обязательно требуется временной промежуток в свойствах GeoJSON.")
        date_range = [time_prop[0][:10], time_prop[1][:10]] # Берем только YYYY-MM-DD
        
        print(f"Запрос данных ICESat-2 для BBOX: {bbox}, Даты: {date_range}")
        
        # 2. Инициализация запроса и скачивание
        tmp_download_dir = f"/tmp/icesat2_{bbox[0]}_{date_range[0]}"
        if os.path.exists(tmp_download_dir):
            shutil.rmtree(tmp_download_dir)
        os.makedirs(tmp_download_dir, exist_ok=True)
        
        # Создаем .netrc файл для автоматической авторизации NASA Earthdata
        netrc_path = Path.home() / ".netrc"
        with open(netrc_path, "w") as f:
            f.write(f"machine urs.earthdata.nasa.gov login {earthdata_user} password {earthdata_pass}\n")
        # Выдаем права только владельцу (требование безопасности для .netrc файлов)
        os.chmod(netrc_path, 0o600) 

        try:
            region = ipx.Query('ATL08', bbox, date_range)
            # icepyx автоматически найдет файл .netrc и авторизуется!
            
            avail_granules = region.avail_granules(ids=True)
            if len(avail_granules) == 0:
                warnings.warn("Нет данных ICESat-2 за этот период в этом районе.")
                # Возвращаем пустой xarray по спецификации
                ds_empty = xr.Dataset()
                ds_empty.to_netcdf(file_to_write)
                return
            
            print(f"Заказ и скачивание {len(avail_granules)} гранул...")
            region.order_granules(skip_preview=True)
            region.download_granules(tmp_download_dir)
            
        except Exception as e:
            raise RuntimeError(f"Ошибка при взаимодействии с API NASA: {e}")

        # 3. Чтение скачанных H5 файлов
        all_lats, all_lons, all_canopy, all_times = [], [], [],[]
        file_paths = glob.glob(os.path.join(tmp_download_dir, '*.h5'))
        
        atlas_epoch = np.datetime64('2018-01-01T00:00:00')
        beams =['gt1l', 'gt1r', 'gt2l', 'gt2r', 'gt3l', 'gt3r']
        
        for filepath in file_paths:
            try:
                with h5py.File(filepath, 'r') as f:
                    for beam in beams:
                        if beam not in f or 'land_segments' not in f[beam]:
                            continue
                        
                        lat_path = f'/{beam}/land_segments/latitude'
                        lon_path = f'/{beam}/land_segments/longitude'
                        h_path = f'/{beam}/land_segments/canopy/h_canopy'
                        t_path = f'/{beam}/land_segments/delta_time'
                        
                        if all(p in f for p in [lat_path, lon_path, h_path, t_path]):
                            lats = f[lat_path][:]
                            lons = f[lon_path][:]
                            heights = f[h_path][:]
                            times = f[t_path][:]
                            
                            # Фильтрация невалидных значений (нормальная высота крон)
                            valid = (heights < 100) & (heights >= 0) 
                            
                            if np.sum(valid) > 0:
                                all_lats.extend(lats[valid])
                                all_lons.extend(lons[valid])
                                all_canopy.extend(heights[valid])
                                all_times.extend(times[valid])
            except Exception as e:
                print(f"Ошибка чтения файла {filepath}: {e}")
                
        # 4. Очистка временной директории
        shutil.rmtree(tmp_download_dir)
        
        if not all_lats:
            warnings.warn("После фильтрации данных не осталось.")
            xr.Dataset().to_netcdf(file_to_write)
            return
            
        # 5. Преобразование в Pandas и форматирование под спецификацию (создание сетки)
        df = pd.DataFrame({
            'latitude': all_lats,
            'longitude': all_lons,
            'canopy_height': all_canopy,
            'delta_time': all_times
        })
        
        # Конвертация времени
        df['time'] = pd.to_datetime('2018-01-01') + pd.to_timedelta(df['delta_time'], unit='s')
        # Округляем время до дня, чтобы было удобнее группировать в xarray
        df['time'] = df['time'].dt.floor('D') 
        
        # Округляем координаты до 3 знаков (примерно 100x100 метров - как раз разрешение ATL08)
        df['latitude'] = df['latitude'].round(3)
        df['longitude'] = df['longitude'].round(3)
        
        # Группируем попадания нескольких фотонов в один пиксель в один день (усредняем)
        df_grouped = df.groupby(['time', 'latitude', 'longitude'])['canopy_height'].mean().reset_index()
        
        # 6. Конвертация в xarray (по спецификации)
        ds = df_grouped.set_index(['time', 'latitude', 'longitude']).to_xarray()
        
        # Оптимизация типов памяти (как указано в доке: float32)
        ds['canopy_height'] = ds['canopy_height'].astype(np.float32)
        
        # Записываем разрешение в атрибуты
        ds.attrs['resolution_meters'] = 100 
        
        # Сохраняем в файл, который потом подхватит следующий этап
        out_dir = os.path.dirname(file_to_write)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
            
        ds.to_netcdf(file_to_write)
        print(f"Данные успешно сохранены в {file_to_write}")

    # Вызов задачи внутри DAG
    parse_task = parse_icesat2_data(
        file_to_read=FILE_TO_READ,
        file_to_write=FILE_TO_WRITE,
        earthdata_user=EARTHDATA_USER,
        earthdata_pass=EARTHDATA_PASS
    )