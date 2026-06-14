(function () {
  const mapElement = document.getElementById("detail-territory-map");
  if (!mapElement || typeof L === "undefined") {
    return;
  }

  const detail = window.AGRO_DETAIL || {};
  const regionView = (detail.regionCenters && detail.regionCenters[detail.region]) || {
    center: [55.6760, 52.1420],
    zoom: 11,
  };

  const map = L.map("detail-territory-map", {
    center: regionView.center,
    zoom: regionView.zoom,
    zoomControl: true,
    attributionControl: false,
    scrollWheelZoom: true,
  });

  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    keepBuffer: 4,
  }).addTo(map);

  L.control
    .attribution({ prefix: false, position: "bottomright" })
    .addAttribution('&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>')
    .addTo(map);

  function addPolygon() {
    if (!detail.polygonGeojson) {
      return;
    }

    try {
      const geojson = JSON.parse(detail.polygonGeojson);
      const layer = L.geoJSON(geojson, {
        style: {
          color: "#1f5f38",
          weight: 3,
          opacity: 0.95,
          fillColor: "#6fbf59",
          fillOpacity: 0.18,
        },
      }).addTo(map);
      const bounds = layer.getBounds();
      if (bounds.isValid()) {
        map.fitBounds(bounds, { padding: [32, 32] });
      }
    } catch (error) {
      map.setView(regionView.center, regionView.zoom);
    }
  }

  map.whenReady(() => {
    addPolygon();
    window.setTimeout(() => map.invalidateSize(), 200);
  });
  window.addEventListener("resize", () => map.invalidateSize());
})();
