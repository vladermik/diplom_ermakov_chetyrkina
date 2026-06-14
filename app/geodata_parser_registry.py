from __future__ import annotations

import os
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_PARSER_ROOT = BASE_DIR / "integrations" / "geodata_parsers"
PARSER_ROOT = Path(os.getenv("GEODATA_PARSERS_ROOT", DEFAULT_PARSER_ROOT))


PARSER_REGISTRY: dict[str, dict[str, Any]] = {
    "sentinel_clouds": {
        "source": "GeodataParsers",
        "module": "sentinel_clouds",
        "entrypoint": "src/parsers/sentinel_clouds/run.py",
        "docs": "src/parsers/sentinel_clouds/README.md",
        "signals": ["cloud_probability", "cloudmask", "shadows"],
        "external_services": ["Google Earth Engine"],
    },
    "landsat_qa": {
        "source": "GeodataParsers",
        "module": "landsat_parser",
        "entrypoint": "src/parsers/landsat_parser/core.py",
        "docs": "src/parsers/landsat_parser/README.md",
        "signals": ["cloud_mask", "shadow_mask", "surface_reflectance"],
        "external_services": ["Google Earth Engine"],
    },
    "era5_land": {
        "source": "GeodataParsers",
        "module": "module_era5",
        "entrypoint": "src/parsers/module_era5/insolation.py",
        "docs": "src/parsers/module_era5/readme.md",
        "signals": ["ssrd", "lai_hv", "lai_lv"],
        "external_services": ["Copernicus Climate Data Store"],
    },
    "dem_terrain": {
        "source": "GeodataParsers",
        "module": "dem_api",
        "entrypoint": "src/parsers/dem_api/src/run.py",
        "docs": "src/parsers/dem_api/readme.md",
        "signals": ["dem", "slope", "aspect", "curvature"],
        "external_services": ["Google Earth Engine"],
    },
    "icesat_atl08": {
        "source": "GeodataParsers",
        "module": "icesat2_atl08",
        "entrypoint": "src/parsers/icesat2_atl08/run.py",
        "docs": "src/parsers/icesat2_atl08/README.md",
        "signals": ["canopy_height"],
        "external_services": ["NASA Earthdata"],
    },
    "osm_population": {
        "source": "GeodataParsers",
        "module": "osm_and_population",
        "entrypoint": "src/parsers/osm_and_population/osm_and_population.py",
        "docs": "src/parsers/osm_and_population/README.md",
        "signals": ["roads_distance", "settlements_distance", "industrial_distance", "population_density"],
        "external_services": ["Overpass API", "Kontur Population"],
    },
}


def parser_status(parser_id: str) -> dict[str, Any]:
    parser = PARSER_REGISTRY[parser_id]
    entrypoint = PARSER_ROOT / parser["entrypoint"]
    docs = PARSER_ROOT / parser["docs"]
    return {
        "id": parser_id,
        "source": parser["source"],
        "module": parser["module"],
        "entrypoint": parser["entrypoint"],
        "docs": parser["docs"],
        "available": entrypoint.exists() and docs.exists(),
        "external_services": parser["external_services"],
        "signals": parser["signals"],
    }


def enrich_data_modules(modules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched = []
    for module in modules:
        parser_id = module["id"]
        if parser_id in PARSER_REGISTRY:
            status = parser_status(parser_id)
            module = {
                **module,
                "parser_source": status["source"],
                "parser_module": status["module"],
                "parser_entrypoint": status["entrypoint"],
                "parser_available": status["available"],
                "external_services": status["external_services"],
            }
        enriched.append(module)
    return enriched


def registry_health() -> dict[str, Any]:
    statuses = [parser_status(parser_id) for parser_id in PARSER_REGISTRY]
    return {
        "root": str(PARSER_ROOT),
        "available": sum(1 for status in statuses if status["available"]),
        "total": len(statuses),
        "parsers": statuses,
    }
