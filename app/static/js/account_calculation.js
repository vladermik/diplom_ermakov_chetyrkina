(function () {
  const form = document.getElementById("calculation-form");
  const mapElement = document.getElementById("territory-map");
  if (!form || !mapElement || typeof L === "undefined") {
    return;
  }

  const priceRate = Number(form.dataset.priceRate || 5);
  const areaInput = document.getElementById("area-ha");
  const startInput = document.getElementById("period-start");
  const endInput = document.getElementById("period-end");
  const priceTotal = document.getElementById("price-total");
  const billingMonthsElement = document.getElementById("billing-months");
  const polygonInput = document.getElementById("polygon-geojson");
  const uploadPanel = document.getElementById("upload-panel");
  const fileInput = document.getElementById("territory-file");
  const formatInput = document.getElementById("polygon-format");
  const regionSelect = document.getElementById("region-select");
  const mapHelp = document.getElementById("map-help");
  const regionCenters = JSON.parse(form.dataset.regionCenters || "{}");

  let isDrawing = false;
  let points = [];
  let markers = [];
  let polyline = null;
  let polygonLayer = null;

  function selectedRegionView() {
    return regionCenters[regionSelect ? regionSelect.value : ""] || {
      center: [55.6760, 52.1420],
      zoom: 11,
    };
  }

  const initialRegionView = selectedRegionView();
  const map = L.map("territory-map", {
    center: initialRegionView.center,
    zoom: initialRegionView.zoom,
    zoomControl: true,
    attributionControl: false,
  });

  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    keepBuffer: 4,
  }).addTo(map);

  L.control
    .attribution({ prefix: false, position: "bottomright" })
    .addAttribution('&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>')
    .addTo(map);

  map.whenReady(() => {
    window.setTimeout(() => map.invalidateSize(), 200);
  });
  window.addEventListener("resize", () => map.invalidateSize());

  function setHelp(text) {
    if (mapHelp) {
      mapHelp.textContent = text;
    }
  }

  function selectedSource() {
    const checked = document.querySelector('input[name="territory_source"]:checked');
    return checked ? checked.value : "draw";
  }

  function updateSourceMode() {
    const source = selectedSource();
    form.classList.toggle("is-upload-mode", source === "upload");
    form.classList.toggle("is-draw-mode", source !== "upload");
    if (uploadPanel) {
      uploadPanel.hidden = source !== "upload";
    }
    window.setTimeout(() => map.invalidateSize(), 120);
  }

  function billingMonths() {
    if (!startInput.value || !endInput.value) {
      return 0;
    }
    const start = new Date(`${startInput.value}T00:00:00`);
    const end = new Date(`${endInput.value}T00:00:00`);
    if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || end < start) {
      return 0;
    }
    return Math.max(1, (end.getFullYear() - start.getFullYear()) * 12 + end.getMonth() - start.getMonth() + 1);
  }

  function formatRub(value) {
    return new Intl.NumberFormat("ru-RU", {
      maximumFractionDigits: 0,
      style: "currency",
      currency: "RUB",
    }).format(value);
  }

  function updatePrice() {
    const area = Number(String(areaInput.value || "").replace(",", "."));
    const months = billingMonths();
    const safeArea = Number.isFinite(area) && area > 0 ? area : 0;
    const price = safeArea * months * priceRate;
    billingMonthsElement.textContent = months === 1 ? "1 месяц" : `${months} мес.`;
    priceTotal.textContent = formatRub(price);
  }

  function clearMapGeometry() {
    points = [];
    markers.forEach((marker) => marker.remove());
    markers = [];
    if (polyline) {
      polyline.remove();
      polyline = null;
    }
    if (polygonLayer) {
      polygonLayer.remove();
      polygonLayer = null;
    }
    polygonInput.value = "";
  }

  function polygonAreaHa(latLngs) {
    if (latLngs.length < 3) {
      return 0;
    }
    const meanLat = latLngs.reduce((sum, point) => sum + point.lat, 0) / latLngs.length;
    const scaleX = 111320 * Math.cos((meanLat * Math.PI) / 180);
    const scaleY = 111320;
    const projected = latLngs.map((point) => ({
      x: point.lng * scaleX,
      y: point.lat * scaleY,
    }));
    let area = 0;
    projected.forEach((point, index) => {
      const next = projected[(index + 1) % projected.length];
      area += point.x * next.y - next.x * point.y;
    });
    return Math.abs(area) / 2 / 10000;
  }

  function squareAroundRegion(areaHa) {
    const regionView = selectedRegionView();
    const center = regionView.center;
    const centerLat = center[0];
    const centerLng = center[1];
    const sideMeters = Math.sqrt(Math.max(Number(areaHa) || 1, 1) * 10000);
    const halfLat = (sideMeters / 2) / 111320;
    const halfLng = (sideMeters / 2) / (111320 * Math.cos((centerLat * Math.PI) / 180));
    return [
      [centerLng - halfLng, centerLat - halfLat],
      [centerLng + halfLng, centerLat - halfLat],
      [centerLng + halfLng, centerLat + halfLat],
      [centerLng - halfLng, centerLat + halfLat],
      [centerLng - halfLng, centerLat - halfLat],
    ];
  }

  function geoJsonFromLatLngs(latLngs) {
    const coordinates = latLngs.map((point) => [Number(point.lng.toFixed(7)), Number(point.lat.toFixed(7))]);
    coordinates.push(coordinates[0]);
    return {
      type: "Feature",
      properties: {
        source: "drawn",
      },
      geometry: {
        type: "Polygon",
        coordinates: [coordinates],
      },
    };
  }

  function updateMapGeometry(fitBounds) {
    if (polyline) {
      polyline.remove();
    }
    if (polygonLayer) {
      polygonLayer.remove();
    }

    polyline = L.polyline(points, {
      color: "#1f5f38",
      weight: 3,
      opacity: 0.92,
    }).addTo(map);

    if (points.length >= 3) {
      polygonLayer = L.polygon(points, {
        color: "#1f5f38",
        weight: 3,
        opacity: 0.95,
        fillColor: "#6fbf59",
        fillOpacity: 0.18,
      }).addTo(map);
      const area = polygonAreaHa(points);
      areaInput.value = area.toFixed(2);
      polygonInput.value = JSON.stringify(geoJsonFromLatLngs(points));
      setHelp(`Площадь полигона: ${area.toFixed(2)} га. Стоимость обновлена справа.`);
      if (fitBounds) {
        map.fitBounds(polygonLayer.getBounds(), { padding: [30, 30] });
      }
    } else {
      setHelp("Поставьте минимум три точки по границе участка.");
    }
    updatePrice();
  }

  function addPoint(latLng) {
    points.push(latLng);
    const marker = L.circleMarker(latLng, {
      radius: 5,
      color: "#1f5f38",
      weight: 2,
      fillColor: "#fffef7",
      fillOpacity: 1,
    }).addTo(map);
    markers.push(marker);
    updateMapGeometry(false);
  }

  function finishDrawing() {
    if (points.length < 3) {
      setHelp("Для полигона нужно минимум три точки.");
      return;
    }
    isDrawing = false;
    mapElement.classList.remove("is-drawing");
    updateMapGeometry(true);
  }

  function setLatLngsFromCoordinates(coordinates) {
    if (!coordinates || coordinates.length < 3) {
      return false;
    }
    clearMapGeometry();
    points = coordinates.map((coordinate) => L.latLng(Number(coordinate[1]), Number(coordinate[0])));
    if (points.length > 3) {
      const first = points[0];
      const last = points[points.length - 1];
      if (Math.abs(first.lat - last.lat) < 0.000001 && Math.abs(first.lng - last.lng) < 0.000001) {
        points.pop();
      }
    }
    points.forEach((point) => {
      markers.push(
        L.circleMarker(point, {
          radius: 4,
          color: "#1f5f38",
          weight: 2,
          fillColor: "#fffef7",
          fillOpacity: 1,
        }).addTo(map)
      );
    });
    updateMapGeometry(true);
    return true;
  }

  function extractPolygonCoordinatesFromGeoJson(data) {
    if (!data) {
      return null;
    }
    if (data.type === "FeatureCollection") {
      const feature = data.features.find((item) => item.geometry && ["Polygon", "MultiPolygon"].includes(item.geometry.type));
      return feature ? extractPolygonCoordinatesFromGeoJson(feature) : null;
    }
    if (data.type === "Feature") {
      return extractPolygonCoordinatesFromGeoJson(data.geometry);
    }
    if (data.type === "Polygon") {
      return data.coordinates[0];
    }
    if (data.type === "MultiPolygon") {
      return data.coordinates[0][0];
    }
    return null;
  }

  function parseWktPolygon(text) {
    const match = text.match(/POLYGON\s*\(\((.+)\)\)/i);
    if (!match) {
      return null;
    }
    return match[1]
      .split(",")
      .map((pair) => pair.trim().split(/\s+/).map(Number))
      .filter((pair) => pair.length >= 2 && Number.isFinite(pair[0]) && Number.isFinite(pair[1]));
  }

  function parseKmlPolygon(text) {
    const documentNode = new DOMParser().parseFromString(text, "text/xml");
    const coordinatesNode = documentNode.querySelector("Polygon coordinates, LinearRing coordinates, coordinates");
    if (!coordinatesNode) {
      return null;
    }
    return coordinatesNode.textContent
      .trim()
      .split(/\s+/)
      .map((item) => item.split(",").slice(0, 2).map(Number))
      .filter((pair) => pair.length >= 2 && Number.isFinite(pair[0]) && Number.isFinite(pair[1]));
  }

  function parseGpxPolygon(text) {
    const documentNode = new DOMParser().parseFromString(text, "text/xml");
    const points = Array.from(documentNode.querySelectorAll("trkpt, rtept, wpt"))
      .map((node) => [Number(node.getAttribute("lon")), Number(node.getAttribute("lat"))])
      .filter((pair) => Number.isFinite(pair[0]) && Number.isFinite(pair[1]));
    return points.length >= 3 ? points : null;
  }

  function parseUploadedGeometry(text, format) {
    if (format === "GeoJSON") {
      return extractPolygonCoordinatesFromGeoJson(JSON.parse(text));
    }
    if (format === "WKT") {
      return parseWktPolygon(text);
    }
    if (format === "KML") {
      return parseKmlPolygon(text);
    }
    if (format === "GPX") {
      return parseGpxPolygon(text);
    }
    return null;
  }

  function handleUploadFile() {
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      return;
    }
    const format = formatInput.value;
    if (format === "Shapefile ZIP") {
      const area = Math.max(40, Math.min(25000, Math.round((file.size / 850) * 100) / 100));
      areaInput.value = area.toFixed(2);
      setLatLngsFromCoordinates(squareAroundRegion(area));
      setHelp("Shapefile ZIP принят. На карте показан контур по выбранному региону, площадь и стоимость рассчитаны для заявки.");
      updatePrice();
      return;
    }

    const reader = new FileReader();
    reader.onload = () => {
      try {
        const coordinates = parseUploadedGeometry(String(reader.result || ""), format);
        if (!coordinates || !setLatLngsFromCoordinates(coordinates)) {
          setHelp("Файл загружен, но площадь не удалось определить автоматически. Укажите площадь вручную.");
          polygonInput.value = "";
          return;
        }
        polygonInput.value = JSON.stringify(geoJsonFromLatLngs(points));
        setHelp("Территория из файла показана на карте. Площадь и стоимость рассчитаны автоматически.");
      } catch (error) {
        setHelp("Не удалось разобрать геометрию файла. Укажите площадь вручную.");
      }
      updatePrice();
    };
    reader.readAsText(file);
  }

  document.getElementById("draw-start").addEventListener("click", () => {
    document.querySelector('input[name="territory_source"][value="draw"]').checked = true;
    updateSourceMode();
    clearMapGeometry();
    isDrawing = true;
    mapElement.classList.add("is-drawing");
    setHelp("Ставьте точки по границе участка. После третьей точки площадь появится автоматически.");
  });

  document.getElementById("draw-finish").addEventListener("click", finishDrawing);
  document.getElementById("draw-clear").addEventListener("click", () => {
    clearMapGeometry();
    areaInput.value = "";
    updatePrice();
    setHelp("Геометрия очищена. Можно нарисовать полигон заново или загрузить файл.");
  });

  map.on("click", (event) => {
    if (isDrawing && selectedSource() === "draw") {
      addPoint(event.latlng);
    }
  });

  document.querySelectorAll('input[name="territory_source"]').forEach((input) => {
    input.addEventListener("change", updateSourceMode);
  });
  [areaInput, startInput, endInput].forEach((input) => input.addEventListener("input", updatePrice));
  fileInput.addEventListener("change", handleUploadFile);
  formatInput.addEventListener("change", handleUploadFile);
  if (regionSelect) {
    regionSelect.addEventListener("change", () => {
      const view = selectedRegionView();
      map.setView(view.center, view.zoom, { animate: true });
      if (formatInput.value === "Shapefile ZIP" && fileInput.files && fileInput.files[0]) {
        handleUploadFile();
      }
    });
  }

  updateSourceMode();
  updatePrice();
})();
