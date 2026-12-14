(() => {
  const root = document.getElementById("station-map");
  if (!root) return;

  const status = document.getElementById("station-map-status");
  const tileWarning = document.getElementById("station-map-tile-warning");
  const apiUrl = root.dataset.stationsUrl;
  const params = {
    q: root.dataset.q || "",
    state: root.dataset.state || "",
    connector: root.dataset.connector || "",
    min_power: root.dataset.minPower || "0",
    favorite: root.dataset.favorite || "0",
  };

  if (!window.L || typeof L.markerClusterGroup !== "function") {
    status.textContent = "The interactive map could not be initialized. Reload to try again.";
    console.error("Leaflet or Leaflet.markercluster failed to load.");
    return;
  }

  const worldBounds = L.latLngBounds([-85.05112878, -180], [85.05112878, 180]);
  const map = L.map("station-map-canvas", {
    minZoom: 4,
    maxZoom: 19,
    maxBounds: worldBounds,
    maxBoundsViscosity: 0.8,
    scrollWheelZoom: true,
    touchZoom: true,
    zoomSnap: 1,
  }).setView([22.9, 79.5], 5);
  function recordMapState() {
    const center = map.getCenter();
    root.dataset.zoom = String(map.getZoom());
    root.dataset.center = `${center.lat.toFixed(5)},${center.lng.toFixed(5)}`;
  }
  map.on("zoomend moveend", recordMapState);
  recordMapState();

  const tiles = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution:
      '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors</a>',
  }).addTo(map);
  tiles.on("tileerror", () => {
    tileWarning.hidden = false;
  });

  const markers = L.markerClusterGroup({
    chunkedLoading: true,
    showCoverageOnHover: false,
    maxClusterRadius: 55,
  }).addTo(map);
  let activeRequest;
  let refreshTimer;
  let requestVersion = 0;

  function addPopupField(container, label, value) {
    const row = document.createElement("p");
    const strong = document.createElement("strong");
    strong.textContent = `${label}: `;
    row.append(strong, document.createTextNode(value || "Not reported"));
    container.append(row);
  }

  function stationPopup(station) {
    const content = document.createElement("div");
    content.className = "station-popup";
    const title = document.createElement("h3");
    title.textContent = station.name || "Charging station";
    content.append(title);
    addPopupField(content, "Operator", station.operator || station.network);
    addPopupField(content, "Address", station.address);
    addPopupField(
      content,
      "City / state",
      [station.city || station.district, station.state].filter(Boolean).join(", "),
    );
    addPopupField(content, "Connectors", station.connectors_text);
    addPopupField(
      content,
      "Maximum power",
      station.max_power_kw ? `${station.max_power_kw} kW` : "",
    );
    addPopupField(content, "Reported tariff", station.pricing);
    addPopupField(content, "Availability", "Unknown; live status is not provided.");

    const navigate = document.createElement("a");
    const query = `${Number(station.latitude)},${Number(station.longitude)}`;
    navigate.href = `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(query)}`;
    navigate.target = "_blank";
    navigate.rel = "noopener noreferrer";
    navigate.className = "primary station-navigation";
    navigate.textContent = "Navigate to this station";
    content.append(navigate);
    return content;
  }

  function markerIcon(station) {
    const connectors = (station.connectors_text || "").toLowerCase();
    const kind = connectors.includes("ccs")
      ? "ccs"
      : connectors.includes("chademo")
        ? "chademo"
        : /type.?2|mennekes/.test(connectors)
          ? "type2"
          : "other";
    return L.divIcon({
      className: `station-marker station-marker-${kind}`,
      html: "<span></span>",
      iconSize: [18, 18],
      iconAnchor: [9, 9],
    });
  }

  function renderMarkers(data) {
    markers.clearLayers();
    for (const station of data.stations) {
      const location = [Number(station.latitude), Number(station.longitude)];
      if (!location.every(Number.isFinite)) continue;
      if (station.cluster_count) {
        const count = Number(station.cluster_count);
        const icon = L.divIcon({
          className: "server-station-cluster",
          html: `<span>${count}</span>`,
          iconSize: [42, 42],
          iconAnchor: [21, 21],
        });
        L.marker(location, { icon, keyboard: true })
          .on("click", () => {
            map.setView(location, Math.min(map.getZoom() + 2, map.getMaxZoom()));
          })
          .addTo(markers);
        continue;
      }

      L.marker(location, {
        icon: markerIcon(station),
        title: station.name || "Charging station",
        alt: station.name || "Charging station",
      })
        .bindPopup(() => stationPopup(station))
        .addTo(markers);
    }

    if (data.total === 0) {
      status.textContent = "No stations match the current map area and filters.";
    } else if (data.clustered) {
      status.textContent = `Showing ${data.stations.length.toLocaleString()} area clusters representing ${data.total.toLocaleString()} stations. Zoom in to inspect stations.`;
    } else {
      status.textContent = `Showing ${data.stations.length.toLocaleString()} of ${data.total.toLocaleString()} stations in this area.`;
    }
  }

  async function loadStations() {
    if (activeRequest) activeRequest.abort();
    activeRequest = new AbortController();
    const requestVersionForFetch = ++requestVersion;
    const bounds = map.getBounds();
    const query = new URLSearchParams({
      ...params,
      west: bounds.getWest().toFixed(6),
      south: bounds.getSouth().toFixed(6),
      east: bounds.getEast().toFixed(6),
      north: bounds.getNorth().toFixed(6),
      zoom: String(Math.round(map.getZoom())),
    });
    status.textContent = "Loading stations…";

    try {
      const response = await fetch(`${apiUrl}?${query}`, {
        signal: activeRequest.signal,
        headers: { Accept: "application/json" },
      });
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || `Station request failed (${response.status}).`);
      }
      if (requestVersionForFetch !== requestVersion) return;
      renderMarkers(data);
    } catch (error) {
      if (error.name === "AbortError") return;
      console.error("Could not load station markers.", error);
      status.textContent = "Could not load station markers. Try moving the map again.";
    }
  }

  function scheduleRefresh() {
    window.clearTimeout(refreshTimer);
    refreshTimer = window.setTimeout(loadStations, 140);
  }

  map.on("moveend", scheduleRefresh);
  document.getElementById("reset-station-map").addEventListener("click", () => {
    map.setView([22.9, 79.5], 5);
  });
  loadStations();
})();
