import pandas as pd
import geopandas as gpd
import xarray as xr


def df_to_xarray(data: pd.DataFrame | gpd.GeoDataFrame) -> xr.Dataset:
    """
    Converts a regular pandas DataFrame or a GeoDataFrame into an xarray.Dataset
    that contains ALL columns (excluding 'geometry', we only extract 'lon' and 'lat' from 'geometry' then delete it).

    Algo:
      1) If 'data' is a GeoDataFrame and has a 'geometry' column, extract 'lon' and 'lat'
         from 'geometry' (via geometry.x, geometry.y) then delete it.
      2) If there are columns named 'time', 'lat', and 'lon', set them as coordinates in the Dataset.
      3) All columns (excluding 'time', 'lat' and 'lon') are stored as data variables.
      4) A new coordinate 'points' is used to represent each row of the original DataFrame.

    :param data: A pandas DataFrame or a GeoDataFrame.
    :return: An xarray.Dataset containing all columns (excluding 'time', 'lat' and 'lon') as data variables,
             plus coordinates for 'points', and optionally 'time', 'lat', 'lon'.

    === Example 1: GeoDataFrame ===
    Original GeoDataFrame:
           city  temperature       time             geometry
    0    Moscow            5 2023-01-01  POINT (37.62 55.75)
    1  New York           -2 2023-01-02    POINT (-74 40.71)

    Resulting xarray.Dataset:
    <xarray.Dataset> Size: 96B
    Dimensions:      (points: 2)
    Coordinates:
      * points       (points) int64 16B 0 1
        time         (points) datetime64[ns] 16B 2023-01-01 2023-01-02
        lat          (points) float64 16B 55.75 40.71
        lon          (points) float64 16B 37.62 -74.0
    Data variables:
        city         (points) object 16B 'Moscow' 'New York'
        temperature  (points) int64 16B 5 -2

    === Example 2: Regular DataFrame ===
    Original DataFrame:
            time    lat    lon  temperature  humidity    city
    0 2021-01-01  55.75  37.62            5        70  Moscow
    1 2021-01-02  59.93  30.33           -3        80     SPB
    2 2021-01-03  51.50  -0.12           10        60  London

    Resulting xarray.Dataset:
    <xarray.Dataset> Size: 168B
    Dimensions:      (points: 3)
    Coordinates:
      * points       (points) int64 24B 0 1 2
        time         (points) datetime64[ns] 24B 2021-01-01 2021-01-02 2021-01-03
        lat          (points) float64 24B 55.75 59.93 51.5
        lon          (points) float64 24B 37.62 30.33 -0.12
    Data variables:
        temperature  (points) int64 24B 5 -3 10
        humidity     (points) int64 24B 70 80 60
        city         (points) object 24B 'Moscow' 'SPB' 'London'
    """
    # Copy the input data to avoid modifying the original
    df = data.copy()

    # If the input is a GeoDataFrame with a 'geometry' column, extract lon/lat
    if isinstance(df, gpd.GeoDataFrame) and "geometry" in df.columns:
        df["lon"] = df.geometry.x
        df["lat"] = df.geometry.y
        # Remove the geometry column, since lat/lon now exist
        df.drop(columns="geometry", inplace=True)

    # Create an empty xarray.Dataset and define a 'points' dimension for rows
    ds = xr.Dataset().assign_coords(points=("points", df.index))

    # If columns named 'time', 'lat', 'lon' exist, set them as coordinates
    if "time" in df.columns:
        ds = ds.assign_coords(time=("points", df["time"]))
    if "lat" in df.columns:
        ds = ds.assign_coords(lat=("points", df["lat"]))
    if "lon" in df.columns:
        ds = ds.assign_coords(lon=("points", df["lon"]))

    # Add each column as a data variable in the Dataset
    for col in df.columns:
        ds[col] = ("points", df[col])

    return ds