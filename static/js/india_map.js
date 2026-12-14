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

  if (root.dataset.mapInitialized === "true") return;
  root.dataset.mapInitialized = "true";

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
  const renderedMarkers = new Map();
  let visibleMarkerKeys = new Set();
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

  function addStationMarker(key, station, location) {
    const entry = { kind: "station", station, marker: null };
    entry.marker = L.marker(location, {
      icon: markerIcon(station),
      title: station.name || "Charging station",
      alt: station.name || "Charging station",
    }).bindPopup(() => stationPopup(entry.station));
    entry.marker.on("popupclose", () => {
      if (!visibleMarkerKeys.has(key) && renderedMarkers.get(key) === entry) {
        markers.removeLayer(entry.marker);
        renderedMarkers.delete(key);
      }
    });
    markers.addLayer(entry.marker);
    renderedMarkers.set(key, entry);
    return entry;
  }

  function addClusterMarker(key, location, count) {
    const icon = L.divIcon({
      className: "server-station-cluster",
      html: `<span>${count}</span>`,
      iconSize: [42, 42],
      iconAnchor: [21, 21],
    });
    const marker = L.marker(location, { icon, keyboard: true }).on("click", () => {
      map.setView(location, Math.min(map.getZoom() + 2, map.getMaxZoom()));
    });
    markers.addLayer(marker);
    const entry = { kind: "cluster", marker };
    renderedMarkers.set(key, entry);
    return entry;
  }

  function updateStationMarker(entry, station, location) {
    const marker = entry.marker;
    const previous = entry.station;
    const currentLocation = marker.getLatLng();
    if (
      currentLocation.lat !== location[0] ||
      currentLocation.lng !== location[1]
    ) {
      marker.setLatLng(location);
    }

    const icon = markerIcon(station);
    if (marker.options.icon.options.className !== icon.options.className) {
      marker.setIcon(icon);
    }
    const title = station.name || "Charging station";
    if (marker.options.title !== title) {
      marker.options.title = title;
      marker.options.alt = title;
      if (marker._icon) {
        marker._icon.title = title;
        marker._icon.alt = title;
      }
    }

    if (JSON.stringify(previous) !== JSON.stringify(station)) {
      entry.station = station;
      if (marker.isPopupOpen()) {
        marker.getPopup().setContent(stationPopup(station));
      }
    }
  }

  function renderMarkers(data) {
    const nextVisibleMarkerKeys = new Set();
    for (const station of data.stations) {
      const location = [Number(station.latitude), Number(station.longitude)];
      if (!location.every(Number.isFinite)) continue;

      if (station.cluster_count) {
        const count = Number(station.cluster_count);
        const key = `cluster:${location[0]}:${location[1]}:${count}`;
        nextVisibleMarkerKeys.add(key);
        if (!renderedMarkers.has(key)) {
          addClusterMarker(key, location, count);
        }
        continue;
      }

      if (station.id == null) continue;
      const key = `station:${station.id}`;
      nextVisibleMarkerKeys.add(key);
      const entry = renderedMarkers.get(key);
      if (entry?.kind === "station") {
        updateStationMarker(entry, station, location);
      } else {
        addStationMarker(key, station, location);
      }
    }

    visibleMarkerKeys = nextVisibleMarkerKeys;
    for (const [key, entry] of renderedMarkers) {
      if (!nextVisibleMarkerKeys.has(key) && !entry.marker.isPopupOpen()) {
        markers.removeLayer(entry.marker);
        renderedMarkers.delete(key);
      }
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
    activeRequest?.abort();
    const controller = new AbortController();
    activeRequest = controller;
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
        signal: controller.signal,
        headers: { Accept: "application/json" },
      });
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || `Station request failed (${response.status}).`);
      }
      if (requestVersionForFetch !== requestVersion) return;
      renderMarkers(data);
    } catch (error) {
      if (error.name === "AbortError" || requestVersionForFetch !== requestVersion)
        return;
      console.error("Could not load station markers.", error);
      status.textContent = "Could not load station markers. Try moving the map again.";
    } finally {
      if (activeRequest === controller) activeRequest = null;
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
