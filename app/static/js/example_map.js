(function () {
  const DEFAULT_POLYGON = [
    [55.7434, 52.0250],
    [55.7418, 52.2460],
    [55.7050, 52.2610],
    [55.6090, 52.2450],
    [55.6102, 52.0310],
    [55.6600, 52.0220],
  ];

  function initExampleMap() {
    const mapElement = document.getElementById("map");
    if (!mapElement || typeof L === "undefined") {
      return;
    }

    const config = window.AGRO_EXAMPLE_MAP || {};
    const polygonCoords = normalizePolygon(config.polygon);
    const tiles = normalizeTiles(config.tiles, config.cellSizeM);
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

    new EmissionGridLayer(tiles, mapElement).addTo(map);
    syncSummary(tiles);

    map.fitBounds(polygonLayer.getBounds(), {
      padding: [30, 30],
    });

    map.whenReady(() => {
      setTimeout(() => map.invalidateSize(), 200);
    });
    window.addEventListener("resize", () => map.invalidateSize());
  }

  function normalizePolygon(rawPolygon) {
    if (!Array.isArray(rawPolygon)) {
      return DEFAULT_POLYGON;
    }

    const polygon = rawPolygon
      .filter((point) => Array.isArray(point) && point.length >= 2)
      .map((point) => [Number(point[0]), Number(point[1])])
      .filter((point) => Number.isFinite(point[0]) && Number.isFinite(point[1]));

    return polygon.length >= 3 ? polygon : DEFAULT_POLYGON;
  }

  function normalizeTiles(rawTiles, cellSizeM) {
    if (!Array.isArray(rawTiles)) {
      return [];
    }

    const normalizedCellSize = Math.max(1, Number(cellSizeM) || 150);
    return rawTiles
      .map((tile, index) => {
        const bounds = Array.isArray(tile.bounds) ? tile.bounds : [];
        const southWest = bounds[0] || [];
        const northEast = bounds[1] || [];
        return {
          id: tile.id || `T-${String(index + 1).padStart(2, "0")}`,
          south: Number(southWest[0]),
          west: Number(southWest[1]),
          north: Number(northEast[0]),
          east: Number(northEast[1]),
          emission_index: Math.round(clamp(Number(tile.emission_index), 0, 100)),
          cell_size_m: normalizedCellSize,
        };
      })
      .filter((tile) => [tile.south, tile.west, tile.north, tile.east, tile.emission_index].every(Number.isFinite));
  }

  function syncSummary(tiles) {
    const tileCount = document.getElementById("tile-count");
    if (tileCount) {
      tileCount.textContent = String(tiles.length);
    }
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

  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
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
    document.addEventListener("DOMContentLoaded", initExampleMap);
  } else {
    initExampleMap();
  }
})();
