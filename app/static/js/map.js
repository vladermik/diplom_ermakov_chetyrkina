(function () {
  const DEFAULT_POLYGON = [
    [55.7434, 52.0250],
    [55.7418, 52.2460],
    [55.7050, 52.2610],
    [55.6090, 52.2450],
    [55.6102, 52.0310],
    [55.6600, 52.0220],
  ];

  const DEFAULT_CONFIG = {
    calculationId: 0,
    region: "Республика Татарстан",
    polygonCoords: DEFAULT_POLYGON,
    targetIndex: 73,
    periodStart: "2026-05-01",
    periodEnd: "2026-05-31",
    areaHa: 22500,
    cellSizeM: 150,
    maxTiles: 4500,
    layerUrl: "",
  };

  async function initResultMap() {
    const mapElement = document.getElementById("map");
    if (!mapElement || typeof L === "undefined") {
      return;
    }

    const config = normalizeConfig(window.AGRO_RESULT_CONFIG || {});
    const serverLayer = await fetchResultLayer(config.layerUrl);
    if (serverLayer) {
      applyServerLayer(config, serverLayer);
    }
    const polygonCoords = config.polygonCoords;
    const map = L.map("map", {
      center: polygonCenter(polygonCoords),
      zoom: 11,
      zoomControl: true,
      attributionControl: false,
      scrollWheelZoom: true,
    });

    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      keepBuffer: 6,
      updateWhenIdle: false,
      updateWhenZooming: false,
    }).addTo(map);

    L.control
      .attribution({
        prefix: false,
        position: "bottomright",
      })
      .addAttribution('&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>')
      .addTo(map);

    map.createPane("fieldPane");
    map.getPane("fieldPane").style.zIndex = 420;
    map.createPane("emissionPane");
    map.getPane("emissionPane").style.zIndex = 430;

    const polygonLayer = L.polygon(polygonCoords, {
      pane: "fieldPane",
      color: "#1f5f38",
      weight: 3,
      opacity: 0.95,
      fillColor: "#2f7d46",
      fillOpacity: 0.10,
      interactive: false,
    }).addTo(map);

    const resultTiles = config.serverTiles.length ? config.serverTiles : createPresentationTiles(polygonLayer, polygonCoords, config);
    syncSummary(config, resultTiles);
    new EmissionGridLayer(resultTiles, mapElement).addTo(map);

    map.fitBounds(polygonLayer.getBounds(), {
      padding: [30, 30],
    });

    map.whenReady(() => {
      setTimeout(() => map.invalidateSize(), 200);
    });

    window.addEventListener("resize", () => map.invalidateSize());
  }

  function normalizeConfig(rawConfig) {
    const config = { ...DEFAULT_CONFIG, ...rawConfig };
    const parsedPolygon = polygonFromGeojson(config.polygonGeojson);
    config.polygonCoords = parsedPolygon.length >= 3 ? parsedPolygon : DEFAULT_POLYGON;
    config.targetIndex = clamp(Number(config.targetIndex) || DEFAULT_CONFIG.targetIndex, 18, 96);
    config.cellSizeM = Math.max(150, Number(config.cellSizeM) || DEFAULT_CONFIG.cellSizeM);
    config.maxTiles = Math.max(1200, Number(config.maxTiles) || DEFAULT_CONFIG.maxTiles);
    config.calculationId = Number(config.calculationId) || 0;
    config.areaHa = Math.max(1, Number(config.areaHa) || DEFAULT_CONFIG.areaHa);
    config.layerUrl = String(config.layerUrl || "");
    config.serverTiles = [];
    return config;
  }

  async function fetchResultLayer(layerUrl) {
    if (!layerUrl || typeof fetch !== "function") {
      return null;
    }

    try {
      const response = await fetch(layerUrl, {
        headers: {
          Accept: "application/json",
        },
      });
      if (!response.ok) {
        return null;
      }
      return await response.json();
    } catch (error) {
      return null;
    }
  }

  function applyServerLayer(config, layer) {
    const polygon = normalizeServerPolygon(layer.polygon);
    const tiles = normalizeServerTiles(layer.tiles);
    if (polygon.length >= 3) {
      config.polygonCoords = polygon;
    }
    if (tiles.length) {
      config.serverTiles = tiles;
    }

    const emissionIndex = Number(layer.emission_index);
    const cellSizeM = Number(layer.cell_size_m);
    const areaHa = Number(layer.area_ha);
    if (Number.isFinite(emissionIndex)) {
      config.targetIndex = clamp(Math.round(emissionIndex), 0, 100);
    }
    if (Number.isFinite(cellSizeM) && cellSizeM > 0) {
      config.cellSizeM = cellSizeM;
    }
    if (Number.isFinite(areaHa) && areaHa > 0) {
      config.areaHa = areaHa;
    }
  }

  function normalizeServerPolygon(polygon) {
    if (!Array.isArray(polygon)) {
      return [];
    }
    return polygon
      .filter((point) => Array.isArray(point) && point.length >= 2)
      .map((point) => [Number(point[0]), Number(point[1])])
      .filter((point) => Number.isFinite(point[0]) && Number.isFinite(point[1]));
  }

  function normalizeServerTiles(tiles) {
    if (!Array.isArray(tiles)) {
      return [];
    }

    return tiles
      .map((tile, index) => ({
        id: tile.id || `T-${String(index + 1).padStart(4, "0")}`,
        south: Number(tile.south),
        west: Number(tile.west),
        north: Number(tile.north),
        east: Number(tile.east),
        emission_index: Math.round(clamp(Number(tile.emission_index), 0, 100)),
        cell_size_m: Math.max(1, Number(tile.cell_size_m) || DEFAULT_CONFIG.cellSizeM),
      }))
      .filter((tile) => [tile.south, tile.west, tile.north, tile.east, tile.emission_index, tile.cell_size_m].every(Number.isFinite));
  }

  function polygonFromGeojson(rawGeojson) {
    if (!rawGeojson) {
      return [];
    }

    try {
      const geojson = typeof rawGeojson === "string" ? JSON.parse(rawGeojson) : rawGeojson;
      const geometry = geojson.type === "Feature" ? geojson.geometry : geojson;
      if (!geometry) {
        return [];
      }

      if (geometry.type === "Polygon") {
        return ringToLatLng(geometry.coordinates[0]);
      }

      if (geometry.type === "MultiPolygon") {
        const rings = geometry.coordinates.map((polygon) => ringToLatLng(polygon[0]));
        return rings.sort((a, b) => bboxArea(b) - bboxArea(a))[0] || [];
      }
    } catch (error) {
      return [];
    }

    return [];
  }

  function ringToLatLng(ring) {
    if (!Array.isArray(ring)) {
      return [];
    }

    const coords = ring
      .filter((point) => Array.isArray(point) && point.length >= 2)
      .map((point) => [Number(point[1]), Number(point[0])])
      .filter((point) => Number.isFinite(point[0]) && Number.isFinite(point[1]));

    if (coords.length > 1) {
      const first = coords[0];
      const last = coords[coords.length - 1];
      if (Math.abs(first[0] - last[0]) < 1e-10 && Math.abs(first[1] - last[1]) < 1e-10) {
        coords.pop();
      }
    }
    return coords;
  }

  function bboxArea(polygon) {
    const bbox = polygonBounds(polygon);
    return Math.abs((bbox.north - bbox.south) * (bbox.east - bbox.west));
  }

  function polygonCenter(polygon) {
    const bbox = polygonBounds(polygon);
    return [(bbox.south + bbox.north) / 2, (bbox.west + bbox.east) / 2];
  }

  function polygonBounds(polygon) {
    const lats = polygon.map((point) => point[0]);
    const lngs = polygon.map((point) => point[1]);
    return {
      south: Math.min(...lats),
      north: Math.max(...lats),
      west: Math.min(...lngs),
      east: Math.max(...lngs),
    };
  }

  function createPresentationTiles(polygonLayer, polygonCoords, config) {
    const bounds = polygonLayer.getBounds();
    const southLimit = bounds.getSouth();
    const northLimit = bounds.getNorth();
    const westLimit = bounds.getWest();
    const eastLimit = bounds.getEast();
    const centerLat = bounds.getCenter().lat;
    const cellSizeM = adaptiveCellSizeMeters(southLimit, northLimit, westLimit, eastLimit, centerLat, config);
    const latStep = cellSizeM / 111320;
    const lngStep = cellSizeM / (111320 * Math.cos((centerLat * Math.PI) / 180));
    const rawTiles = [];

    let row = 0;
    for (let south = southLimit; south < northLimit; south += latStep) {
      let col = 0;
      for (let west = westLimit; west < eastLimit; west += lngStep) {
        const north = south + latStep;
        const east = west + lngStep;

        if (cellIntersectsPolygon(south, west, north, east, polygonCoords)) {
          const centerLng = west + lngStep / 2;
          const centerLatCell = south + latStep / 2;
          rawTiles.push({
            id: `T-${String(rawTiles.length + 1).padStart(4, "0")}`,
            row,
            col,
            south,
            west,
            north,
            east,
            centerLat: centerLatCell,
            centerLng,
            raw: presentationScore(centerLatCell, centerLng, row, col, {
              ...config,
              southLimit,
              northLimit,
              westLimit,
              eastLimit,
            }),
          });
        }

        col += 1;
      }
      row += 1;
    }

    const smoothed = smoothTiles(rawTiles);
    const rawMean = smoothed.reduce((sum, tile) => sum + tile.raw, 0) / Math.max(1, smoothed.length);
    return smoothed.map((tile, index) => {
      const emissionIndex = Math.round(clamp(tile.raw + config.targetIndex - rawMean, 0, 100));
      return {
        ...tile,
        id: `T-${String(index + 1).padStart(4, "0")}`,
        emission_index: emissionIndex,
        cell_size_m: cellSizeM,
      };
    });
  }

  function adaptiveCellSizeMeters(south, north, west, east, centerLat, config) {
    const latStep = config.cellSizeM / 111320;
    const lngStep = config.cellSizeM / (111320 * Math.cos((centerLat * Math.PI) / 180));
    const estimatedRows = Math.max(1, Math.ceil((north - south) / latStep));
    const estimatedCols = Math.max(1, Math.ceil((east - west) / lngStep));
    const estimatedTiles = estimatedRows * estimatedCols;
    if (estimatedTiles <= config.maxTiles) {
      return config.cellSizeM;
    }
    return Math.ceil((config.cellSizeM * Math.sqrt(estimatedTiles / config.maxTiles)) / 10) * 10;
  }

  function presentationScore(lat, lng, row, col, config) {
    const x = normalize(lng, config.westLimit, config.eastLimit);
    const y = normalize(lat, config.southLimit, config.northLimit);
    const seed = config.calculationId * 0.137 + config.areaHa * 0.000017;
    const base = 52 + regionalOffset(config.region) + seasonalOffset(config.periodStart, config.periodEnd);

    const hotspots = [
      { x: 0.18 + seededWave(seed, 1) * 0.07, y: 0.72 + seededWave(seed, 2) * 0.08, radius: 0.24, weight: 18 },
      { x: 0.82 + seededWave(seed, 3) * 0.06, y: 0.30 + seededWave(seed, 4) * 0.07, radius: 0.19, weight: 14 },
      { x: 0.58 + seededWave(seed, 5) * 0.08, y: 0.54 + seededWave(seed, 6) * 0.08, radius: 0.15, weight: 9 },
    ];
    const coolingZones = [
      { x: 0.30 + seededWave(seed, 7) * 0.08, y: 0.28 + seededWave(seed, 8) * 0.08, radius: 0.22, weight: 10 },
      { x: 0.72 + seededWave(seed, 9) * 0.08, y: 0.80 + seededWave(seed, 10) * 0.07, radius: 0.18, weight: 7 },
    ];
    const corridor = corridorInfluence(x, y, seed);
    const gradient = 6.5 * x + 4.0 * (1 - y);
    const texture = deterministicTexture(row, col, seed);
    const positive = hotspots.reduce((sum, hotspot) => sum + gaussianUnit(x, y, hotspot), 0);
    const negative = coolingZones.reduce((sum, zone) => sum + gaussianUnit(x, y, zone), 0);

    return clamp(base + gradient + corridor + positive - negative + texture, 0, 100);
  }

  function regionalOffset(region) {
    const text = String(region || "").toLowerCase();
    if (text.includes("ставроп")) {
      return 7;
    }
    if (text.includes("татарстан")) {
      return 5;
    }
    if (text.includes("краснодар")) {
      return 6;
    }
    if (text.includes("ростов")) {
      return 5;
    }
    return 3;
  }

  function seasonalOffset(periodStart, periodEnd) {
    const dates = [new Date(periodStart), new Date(periodEnd)].filter((date) => !Number.isNaN(date.getTime()));
    if (!dates.length) {
      return 0;
    }
    const month = dates.reduce((sum, date) => sum + date.getMonth() + 1, 0) / dates.length;
    return 3.5 * Math.sin(((month - 4) / 12) * Math.PI * 2);
  }

  function seededWave(seed, salt) {
    const raw = Math.sin(seed * 41.17 + salt * 13.31) * 43758.5453;
    return (raw - Math.floor(raw)) * 2 - 1;
  }

  function gaussianUnit(x, y, item) {
    const dx = x - item.x;
    const dy = y - item.y;
    return item.weight * Math.exp(-(dx * dx + dy * dy) / (2 * item.radius * item.radius));
  }

  function corridorInfluence(x, y, seed) {
    const start = { x: 0.08, y: 0.58 + seededWave(seed, 11) * 0.10 };
    const end = { x: 0.92, y: 0.42 + seededWave(seed, 12) * 0.10 };
    const distance = distanceToSegmentUnit(x, y, start, end);
    return 7.5 * Math.exp(-(distance * distance) / (2 * 0.055 * 0.055));
  }

  function distanceToSegmentUnit(x, y, start, end) {
    const dx = end.x - start.x;
    const dy = end.y - start.y;
    const lengthSquared = dx * dx + dy * dy;
    const t = lengthSquared === 0 ? 0 : clamp(((x - start.x) * dx + (y - start.y) * dy) / lengthSquared, 0, 1);
    const px = start.x + t * dx;
    const py = start.y + t * dy;
    return Math.sqrt((x - px) ** 2 + (y - py) ** 2);
  }

  function deterministicTexture(row, col, seed) {
    const coarse = 1.9 * Math.sin(row * 0.19 + seed * 2.1) + 1.4 * Math.cos(col * 0.17 - seed * 1.7);
    const fine = 0.55 * Math.sin(row * 0.73 + col * 0.41 + seed);
    return coarse + fine;
  }

  function smoothTiles(tiles) {
    const byCell = new Map(tiles.map((tile) => [`${tile.row}:${tile.col}`, tile]));
    return tiles.map((tile) => {
      let sum = tile.raw * 2.2;
      let weight = 2.2;
      for (let dRow = -1; dRow <= 1; dRow += 1) {
        for (let dCol = -1; dCol <= 1; dCol += 1) {
          if (dRow === 0 && dCol === 0) {
            continue;
          }
          const neighbor = byCell.get(`${tile.row + dRow}:${tile.col + dCol}`);
          if (neighbor) {
            sum += neighbor.raw;
            weight += 1;
          }
        }
      }
      return { ...tile, raw: sum / weight };
    });
  }

  function syncSummary(config, tiles) {
    if (!tiles.length) {
      return;
    }
    const meanIndex = Math.round(tiles.reduce((sum, tile) => sum + tile.emission_index, 0) / tiles.length);
    setText("result-emission-index", String(meanIndex));
    setText("tile-count", String(tiles.length));
    setText("result-cell-size", String(tiles[0].cell_size_m));
  }

  function setText(id, value) {
    const element = document.getElementById(id);
    if (element) {
      element.textContent = value;
    }
  }

  function getColorByEmissionIndex(value) {
    if (value <= 20) {
      return "#1b7837";
    }
    if (value <= 40) {
      return "#7bc96f";
    }
    if (value <= 60) {
      return "#f2d45c";
    }
    if (value <= 80) {
      return "#f28e2b";
    }
    return "#d9433f";
  }

  function getLabelByEmissionIndex(value) {
    if (value <= 20) {
      return "очень низкая";
    }
    if (value <= 40) {
      return "низкая";
    }
    if (value <= 60) {
      return "средняя";
    }
    if (value <= 80) {
      return "высокая";
    }
    return "очень высокая";
  }

  function hexToRgba(hex, alpha) {
    const value = hex.replace("#", "");
    const r = parseInt(value.slice(0, 2), 16);
    const g = parseInt(value.slice(2, 4), 16);
    const b = parseInt(value.slice(4, 6), 16);
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  function normalize(value, min, max) {
    if (Math.abs(max - min) < 1e-10) {
      return 0.5;
    }
    return clamp((value - min) / (max - min), 0, 1);
  }

  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function pointInPolygon(point, polygon) {
    const [lat, lng] = point;
    let inside = false;
    for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i, i += 1) {
      const [latI, lngI] = polygon[i];
      const [latJ, lngJ] = polygon[j];
      const crosses = latI > lat !== latJ > lat;
      if (crosses) {
        const lngOnEdge = ((lngJ - lngI) * (lat - latI)) / (latJ - latI) + lngI;
        if (lng < lngOnEdge) {
          inside = !inside;
        }
      }
    }
    return inside;
  }

  function ccw(a, b, c) {
    return (c[0] - a[0]) * (b[1] - a[1]) > (b[0] - a[0]) * (c[1] - a[1]);
  }

  function segmentsIntersect(a, b, c, d) {
    return ccw(a, c, d) !== ccw(b, c, d) && ccw(a, b, c) !== ccw(a, b, d);
  }

  function pointInBbox(point, south, west, north, east) {
    const [lat, lng] = point;
    return south <= lat && lat <= north && west <= lng && lng <= east;
  }

  function cellIntersectsPolygon(south, west, north, east, polygon) {
    const corners = [
      [south, west],
      [south, east],
      [north, east],
      [north, west],
    ];

    if (corners.some((corner) => pointInPolygon(corner, polygon))) {
      return true;
    }
    if (polygon.some((point) => pointInBbox(point, south, west, north, east))) {
      return true;
    }

    const cellEdges = corners.map((corner, index) => [corner, corners[(index + 1) % corners.length]]);
    const polygonEdges = polygon.map((point, index) => [point, polygon[(index + 1) % polygon.length]]);
    return cellEdges.some(([a, b]) => polygonEdges.some(([c, d]) => segmentsIntersect(a, b, c, d)));
  }

  const EmissionGridLayer = L.Layer.extend({
    initialize(tiles, mapElement) {
      this._tiles = tiles;
      this._mapElement = mapElement;
    },

    onAdd(targetMap) {
      this._map = targetMap;
      this._canvas = L.DomUtil.create("canvas", "emission-grid-canvas leaflet-zoom-animated");
      this._ctx = this._canvas.getContext("2d");
      this._tooltip = L.tooltip({
        className: "tile-tooltip",
        direction: "top",
        offset: [0, -8],
        opacity: 0.96,
      });
      targetMap.getPane("emissionPane").appendChild(this._canvas);
      targetMap.on("move zoom resize viewreset zoomend moveend", this._reset, this);
      targetMap.on("mousemove", this._handleMouseMove, this);
      targetMap.on("mouseout", this._closeTooltip, this);
      targetMap.on("click", this._handleClick, this);
      this._reset();
    },

    onRemove(targetMap) {
      L.DomUtil.remove(this._canvas);
      targetMap.off("move zoom resize viewreset zoomend moveend", this._reset, this);
      targetMap.off("mousemove", this._handleMouseMove, this);
      targetMap.off("mouseout", this._closeTooltip, this);
      targetMap.off("click", this._handleClick, this);
      this._closeTooltip();
    },

    _reset() {
      const size = this._map.getSize();
      const topLeft = this._map.containerPointToLayerPoint([0, 0]);
      L.DomUtil.setPosition(this._canvas, topLeft);
      this._canvas.width = size.x;
      this._canvas.height = size.y;
      this._draw();
    },

    _draw() {
      const ctx = this._ctx;
      ctx.clearRect(0, 0, this._canvas.width, this._canvas.height);
      ctx.lineWidth = 0.8;
      ctx.strokeStyle = "rgba(255, 255, 255, 0.74)";

      this._tiles.forEach((tile) => {
        const nw = this._map.latLngToContainerPoint([tile.north, tile.west]);
        const se = this._map.latLngToContainerPoint([tile.south, tile.east]);
        const width = se.x - nw.x;
        const height = se.y - nw.y;
        if (width <= 0 || height <= 0) {
          return;
        }

        ctx.fillStyle = hexToRgba(getColorByEmissionIndex(tile.emission_index), 0.64);
        ctx.fillRect(nw.x, nw.y, width, height);
        ctx.strokeRect(nw.x, nw.y, width, height);
      });
    },

    _findTile(latlng) {
      const lat = latlng.lat;
      const lng = latlng.lng;
      return this._tiles.find((tile) => tile.south <= lat && lat <= tile.north && tile.west <= lng && lng <= tile.east);
    },

    _tileHtml(tile) {
      return `
        <div class="map-popup-card">
          <div class="map-popup-title">Ячейка ${tile.id}</div>
          <div class="map-popup-row">
            <span>emission_index</span>
            <strong>${tile.emission_index} / 100</strong>
          </div>
          <div class="map-popup-row">
            <span>Уровень нагрузки</span>
            <strong>${getLabelByEmissionIndex(tile.emission_index)}</strong>
          </div>
          <div class="map-popup-row">
            <span>Размер ячейки</span>
            <strong>${tile.cell_size_m} м</strong>
          </div>
        </div>
      `;
    },

    _handleMouseMove(event) {
      const tile = this._findTile(event.latlng);
      if (!tile) {
        this._closeTooltip();
        this._mapElement.classList.remove("is-hovering-tile");
        return;
      }

      this._mapElement.classList.add("is-hovering-tile");
      this._tooltip.setLatLng(event.latlng).setContent(this._tileHtml(tile));
      if (!this._map.hasLayer(this._tooltip)) {
        this._tooltip.addTo(this._map);
      }
    },

    _handleClick(event) {
      const tile = this._findTile(event.latlng);
      if (!tile) {
        return;
      }
      L.popup({
        className: "tile-popup",
        minWidth: 360,
        maxWidth: 460,
      })
        .setLatLng(event.latlng)
        .setContent(this._tileHtml(tile))
        .openOn(this._map);
    },

    _closeTooltip() {
      if (this._tooltip && this._map.hasLayer(this._tooltip)) {
        this._map.removeLayer(this._tooltip);
      }
    },
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initResultMap);
  } else {
    initResultMap();
  }
})();
