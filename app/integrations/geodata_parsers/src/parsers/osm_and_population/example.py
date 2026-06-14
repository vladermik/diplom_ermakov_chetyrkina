from osm_and_population import *

geojson_sq_ryazan = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {
                "name": "Bounding box of Khasansky District, Primorsky Krai"
            },
            "geometry": {
                "type": "Polygon",
                "coordinates": [[
                    [130.9, 42.6],
                    [130.9, 43.1],
                    [131.9, 43.1],
                    [131.9, 42.6],
                    [130.9, 42.6]
                ]]
            }
        }
    ]
}

ds = get_data(geojson=geojson_sq_ryazan)