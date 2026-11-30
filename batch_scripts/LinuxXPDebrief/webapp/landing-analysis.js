const MAP_WIDTH = 960;
const MAP_HEIGHT = 460;
const MAP_NS = "http://www.w3.org/2000/svg";

const airportLayer = document.querySelector("#landing-airports");
const leaderLayer = document.querySelector("#landing-airport-leaders");
const landmassLayer = document.querySelector("#landing-landmasses");
const airportCount = document.querySelector("#landing-airport-count");
const mapSelection = document.querySelector("#landing-map-selection");
const mapNote = document.querySelector("#landing-map-note");
const errorState = document.querySelector("#landing-error");
const landingStatus = document.querySelector("#landing-status");
const resultsTitle = document.querySelector("#landing-results-title");
const resultsCount = document.querySelector("#landing-results-count");
const resultsDescription = document.querySelector("#landing-results-description");
const runwayFilters = document.querySelector("#landing-runway-filters");
const profileGrid = document.querySelector("#landing-profile-grid");
const emptyState = document.querySelector("#landing-empty");
const emptyTitle = document.querySelector("#landing-empty-title");
const emptyDescription = document.querySelector("#landing-empty-description");
let landingAirports = [];
let landingCoordinates = Object.create(null);
let selectedRunway = null;

function project(latitude, longitude) {
  return {
    x: ((longitude + 180) / 360) * MAP_WIDTH,
    y: ((90 - latitude) / 180) * MAP_HEIGHT,
  };
}

function createSvgElement(tagName, attributes = {}) {
  const element = document.createElementNS(MAP_NS, tagName);
  for (const [name, value] of Object.entries(attributes)) {
    element.setAttribute(name, value);
  }
  return element;
}

function createAirportMarker(airport, point, selectedAirport) {
  const selected = airport.icao === selectedAirport;
  const marker = document.createElement("button");
  marker.type = "button";
  marker.className = `landing-airport-node${selected ? " is-active" : ""}`;
  marker.style.left = `${(point.x / MAP_WIDTH) * 100}%`;
  marker.style.top = `${(point.y / MAP_HEIGHT) * 100}%`;
  marker.setAttribute(
    "aria-label",
    `${airport.icao}, ${airport.flightCount} ${airport.flightCount === 1 ? "flight" : "flights"}`,
  );
  marker.setAttribute("aria-pressed", String(selected));
  marker.dataset.airport = airport.icao;
  const label = document.createElement("span");
  label.textContent = airport.icao;
  marker.append(label);
  marker.addEventListener("click", () => selectAirport(airport));
  return marker;
}

function renderAirports(airports, coordinates, selectedAirport = null) {
  airportLayer.replaceChildren();
  leaderLayer.replaceChildren();
  const positions = airports
    .map((airport) => {
      const location = coordinates[airport.icao];
      return location ? { airport, ...project(location.latitude, location.longitude) } : null;
    })
    .filter(Boolean);

  for (let iteration = 0; iteration < 80; iteration += 1) {
    let adjusted = false;
    for (let first = 0; first < positions.length; first += 1) {
      for (let second = first + 1; second < positions.length; second += 1) {
        const firstPoint = positions[first];
        const secondPoint = positions[second];
        let deltaX = secondPoint.x - firstPoint.x;
        let deltaY = secondPoint.y - firstPoint.y;
        let distance = Math.hypot(deltaX, deltaY);
        if (distance >= 34) {
          continue;
        }
        if (distance < 0.01) {
          const angle = ((first + second + 1) * Math.PI) / 4;
          deltaX = Math.cos(angle);
          deltaY = Math.sin(angle);
          distance = 1;
        }
        const displacement = (34 - distance) / 2;
        const unitX = deltaX / distance;
        const unitY = deltaY / distance;
        firstPoint.x = Math.min(944, Math.max(16, firstPoint.x - unitX * displacement));
        firstPoint.y = Math.min(444, Math.max(16, firstPoint.y - unitY * displacement));
        secondPoint.x = Math.min(944, Math.max(16, secondPoint.x + unitX * displacement));
        secondPoint.y = Math.min(444, Math.max(16, secondPoint.y + unitY * displacement));
        adjusted = true;
      }
    }
    if (!adjusted) {
      break;
    }
  }

  for (const position of positions) {
    const airport = position.airport;
    const actual = project(
      coordinates[airport.icao].latitude,
      coordinates[airport.icao].longitude,
    );
    if (Math.hypot(position.x - actual.x, position.y - actual.y) > 1) {
      leaderLayer.append(
        createSvgElement("line", {
          class: "landing-airport-leader",
          x1: actual.x,
          y1: actual.y,
          x2: position.x,
          y2: position.y,
        }),
      );
    }
    airportLayer.append(
      createAirportMarker(airport, position, selectedAirport),
    );
  }
}

function getProfileRunway(profile) {
  if (typeof profile.runway === "string" && /^[A-Z0-9-]+$/.test(profile.runway)) {
    return profile.runway;
  }
  const match = /_RWY_([A-Z0-9-]+)_flight_profile\.png$/i.exec(profile.name);
  return match ? match[1].toUpperCase() : null;
}

function renderRunwayFilters(airport) {
  runwayFilters.replaceChildren();
  const runways = airport.runways;
  const profileRunways = airport.profiles.map(getProfileRunway);
  selectedRunway = profileRunways.find((runway) => runways.includes(runway)) ?? runways[0] ?? null;
  runwayFilters.hidden = runways.length === 0;
  for (const runway of runways) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "flight-filter";
    button.dataset.runwayFilter = runway;
    button.textContent = `RWY ${runway}`;
    button.setAttribute("aria-pressed", String(runway === selectedRunway));
    button.classList.toggle("is-active", runway === selectedRunway);
    button.addEventListener("click", () => {
      selectedRunway = runway;
      for (const filterButton of runwayFilters.querySelectorAll("[data-runway-filter]")) {
        const active = filterButton.dataset.runwayFilter === selectedRunway;
        filterButton.classList.toggle("is-active", active);
        filterButton.setAttribute("aria-pressed", String(active));
      }
      renderProfiles(airport);
    });
    runwayFilters.append(button);
  }
}

function renderProfiles(airport) {
  profileGrid.replaceChildren();
  const profiles = selectedRunway === null
    ? []
    : airport.profiles.filter((profile) => getProfileRunway(profile) === selectedRunway);
  for (const profile of profiles) {
    const figure = document.createElement("figure");
    figure.className = "landing-profile-card";
    const image = document.createElement("img");
    const imageUrl = new URL(`./${profile.src}`, document.baseURI);
    if (profile.version) {
      imageUrl.searchParams.set("v", profile.version);
    }
    image.src = imageUrl.href;
    image.alt = `Landing profile ${profile.name} at ${airport.icao}`;
    image.loading = "lazy";
    const caption = document.createElement("figcaption");
    caption.textContent = profile.name;
    figure.append(image, caption);
    profileGrid.append(figure);
  }

  const hasProfiles = profiles.length > 0;
  emptyState.hidden = hasProfiles;
  emptyTitle.textContent = selectedRunway === null
    ? "Runway data unavailable"
    : `No landing profiles available for RWY ${selectedRunway}`;
  emptyDescription.textContent = selectedRunway === null
    ? `No runway-direction data has been generated for ${airport.icao}.`
    : `No landing profiles for ${airport.icao} on runway ${selectedRunway} have been published.`;
  resultsDescription.textContent = selectedRunway === null
    ? `No runway directions are available for ${airport.icao}.`
    : `${profiles.length.toLocaleString()} landing profile ${profiles.length === 1 ? "image" : "images"} available for runway ${selectedRunway} at ${airport.icao}.`;
}

function selectAirport(airport) {
  selectedRunway = null;
  renderAirports(landingAirports, landingCoordinates, airport.icao);
  mapSelection.textContent = `${airport.icao} · ${airport.flightCount} ${airport.flightCount === 1 ? "flight" : "flights"}`;
  resultsTitle.textContent = `${airport.icao} landing profiles`;
  resultsCount.textContent =
    `${airport.flightCount.toLocaleString()} ${airport.flightCount === 1 ? "flight" : "flights"}`;
  renderRunwayFilters(airport);
  renderProfiles(airport);
}

async function fetchJson(url, label) {
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) {
    throw new Error(`${label} request failed (${response.status} ${response.statusText}).`);
  }
  return response.json();
}

async function loadLandingAnalysis() {
  try {
    const [manifest, airportData, landData] = await Promise.all([
      fetchJson("./data/landings/manifest.json", "Landing profile index"),
      fetchJson("./data/airports.json", "Airport coordinates"),
      fetchJson("./data/world-land.json", "Coastline data"),
    ]);

    if (manifest.version !== 2 || !Array.isArray(manifest.airports)) {
      throw new Error("The landing profile index has an unsupported format.");
    }
    if (
      !airportData.airports ||
      typeof airportData.airports !== "object" ||
      Array.isArray(airportData.airports)
    ) {
      throw new Error("The airport coordinate lookup has an unsupported format.");
    }
    if (typeof landData.path !== "string" || landData.path.length === 0) {
      throw new Error("The coastline data has an unsupported format.");
    }

    const coordinates = airportData.airports;
    const airports = manifest.airports;
    for (const airport of airports) {
      if (
        !/^[A-Z0-9]{4}$/.test(airport.icao) ||
        !Number.isInteger(airport.flightCount) ||
        !Array.isArray(airport.runways) ||
        airport.runways.some((runway) => typeof runway !== "string" || !/^(?:0[1-9]|[12][0-9]|3[0-6])[LCR]?$/.test(runway)) ||
        !Array.isArray(airport.profiles)
      ) {
        throw new Error("The landing profile index contains an invalid airport entry.");
      }
      const airportCoordinates = coordinates[airport.icao];
      if (
        airportCoordinates &&
        (!Number.isFinite(airportCoordinates.latitude) ||
          airportCoordinates.latitude < -90 ||
          airportCoordinates.latitude > 90 ||
          !Number.isFinite(airportCoordinates.longitude) ||
          airportCoordinates.longitude < -180 ||
          airportCoordinates.longitude > 180)
      ) {
        throw new Error(`The airport coordinate lookup contains invalid data for ${airport.icao}.`);
      }
      for (const profile of airport.profiles) {
        if (
          typeof profile.src !== "string" ||
          !profile.src.startsWith(`data/landings/${airport.icao}/`) ||
          typeof profile.name !== "string" ||
          !getProfileRunway(profile) ||
          !airport.runways.includes(getProfileRunway(profile))
        ) {
          throw new Error(`The landing profile index contains an invalid image for ${airport.icao}.`);
        }
      }
    }

    const landmass = createSvgElement("path", {
      d: landData.path,
      class: "landmass",
      "fill-rule": "evenodd",
    });
    landmassLayer.replaceChildren(landmass);
    renderAirports(airports, coordinates);
    landingAirports = airports;
    landingCoordinates = coordinates;
    airportCount.textContent =
      `${airports.length.toLocaleString()} ${airports.length === 1 ? "destination airport" : "destination airports"}`;

    const missingCoordinates = airports
      .filter((airport) => !coordinates[airport.icao])
      .map((airport) => airport.icao);
    const messages = [];
    if (missingCoordinates.length > 0) {
      messages.push(
        `Airport coordinates are unavailable for ${missingCoordinates.join(", ")}.`,
      );
    }
    if (airports.length === 0) {
      messages.push("No destination airports were found in the flight log.");
    }
    mapNote.textContent = messages.join(" ");
    mapNote.hidden = messages.length === 0;
    landingStatus.textContent = "Landing analysis loaded";
  } catch (error) {
    landingStatus.textContent = "Unable to load landing analysis";
    errorState.textContent =
      `${error instanceof Error ? error.message : "Unexpected error"} Check that landing data and map files are available.`;
    errorState.hidden = false;
  }
}

loadLandingAnalysis();
