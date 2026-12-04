const MAP_WIDTH = 960;
const MAP_HEIGHT = 460;
const MAP_NS = "http://www.w3.org/2000/svg";
const IDEAL_APPROACH_ANGLE_DEG = 3;
const THRESHOLD_CROSSING_HEIGHT_FT = 50;
const METERS_TO_FEET = 3.280839895;
const TOP_VIEW_AIRCRAFT_PATH =
  "M0 -8 L2 -2.5 L7 -0.5 L7 1.5 L2 0.8 L1.5 4.5 L4 5.8 L4 7 L0 5.8 L-4 7 L-4 5.8 L-1.5 4.5 L-2 0.8 L-7 1.5 L-7 -0.5 L-2 -2.5 Z";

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
const chartControls = document.querySelector("#landing-chart-controls");
const landingFlightFilters = document.querySelector("#landing-flight-filters");
const approachWindowFilters = document.querySelector("#landing-approach-window");
const runwayOverlayToggle = document.querySelector("#landing-runway-toggle");
const runwayProfileToggle = document.querySelector("#landing-runway-profile-toggle");
const comparisonStatus = document.querySelector("#landing-comparison-status");
const comparisonError = document.querySelector("#landing-comparison-error");
const comparisonChart = document.querySelector("#landing-comparison-chart");
const flightMetrics = document.querySelector("#landing-flight-metrics");
const flightScrubber = document.querySelector("#landing-flight-scrubber");
const flightPosition = document.querySelector("#landing-flight-position");
const flightPositionValue = document.querySelector("#landing-flight-position-value");
const imageHeading = document.querySelector("#landing-image-heading");
const profileGrid = document.querySelector("#landing-profile-grid");
const emptyState = document.querySelector("#landing-empty");
const emptyTitle = document.querySelector("#landing-empty-title");
const emptyDescription = document.querySelector("#landing-empty-description");
let landingAirports = [];
let landingCoordinates = Object.create(null);
let selectedRunway = null;
let profileRequestId = 0;
let selectedComparisonFlights = [];
let selectedApproachWindowNm = 3;
let approachProgress = 0;
let runwayProfileEnabled = true;
const FLIGHT_COLORS = ["#56d3c2", "#f0a36d", "#8ba8ff", "#d18be0", "#f1d36b", "#70b77e", "#f17c8c"];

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

function isValidLandingData(data, airport, runway) {
  return (
    data &&
    data.version === 1 &&
    data.airport === airport &&
    data.runway === runway &&
    typeof data.flight === "string" &&
    typeof data.aircraft === "string" &&
    (data.runwayProfileSource === undefined ||
      data.runwayProfileSource === "terrain" ||
      data.runwayProfileSource === "flat") &&
    (data.runwayHeadingTrueDeg === undefined ||
      Number.isFinite(data.runwayHeadingTrueDeg)) &&
    data.runwayProfile &&
    Number.isFinite(data.runwayProfile.lengthM) &&
    Number.isFinite(data.runwayProfile.widthM) &&
    Array.isArray(data.runwayProfile.distanceM) &&
    Array.isArray(data.runwayProfile.elevationFtMsl) &&
    data.runwayProfile.distanceM.length > 1 &&
    data.runwayProfile.distanceM.length === data.runwayProfile.elevationFtMsl.length &&
    data.runwayProfile.distanceM.every(Number.isFinite) &&
    data.runwayProfile.elevationFtMsl.every(Number.isFinite) &&
    Array.isArray(data.samples) &&
    data.samples.length > 1 &&
    data.samples.every(
      (sample) =>
        Number.isFinite(sample.timeSeconds) &&
        Number.isFinite(sample.distanceM) &&
        Number.isFinite(sample.lateralOffsetM) &&
        (sample.altitudeFtMsl === null || Number.isFinite(sample.altitudeFtMsl)) &&
        (sample.speedKias === undefined ||
          sample.speedKias === null ||
          Number.isFinite(sample.speedKias)) &&
        (sample.verticalSpeedFpm === undefined ||
          sample.verticalSpeedFpm === null ||
          Number.isFinite(sample.verticalSpeedFpm)) &&
        (sample.headingTrueDeg === undefined ||
          sample.headingTrueDeg === null ||
          Number.isFinite(sample.headingTrueDeg)) &&
        (sample.windSpeedKts === undefined ||
          sample.windSpeedKts === null ||
          Number.isFinite(sample.windSpeedKts)) &&
        (sample.windFromTrueDeg === undefined ||
          sample.windFromTrueDeg === null ||
          Number.isFinite(sample.windFromTrueDeg)),
    )
  );
}

function formatMetric(value, suffix = "", fractionDigits = 0) {
  return Number.isFinite(value)
    ? `${value.toLocaleString(undefined, {
        minimumFractionDigits: fractionDigits,
        maximumFractionDigits: fractionDigits,
      })}${suffix}`
    : "—";
}

function getApproachAngleDegrees(sample, thresholdElevationFtMsl) {
  const horizontalDistanceFt = -sample.distanceM * METERS_TO_FEET;
  if (
    !Number.isFinite(sample.altitudeFtMsl) ||
    !Number.isFinite(horizontalDistanceFt) ||
    horizontalDistanceFt <= 0
  ) {
    return null;
  }
  const thresholdCrossingAltitude =
    thresholdElevationFtMsl + THRESHOLD_CROSSING_HEIGHT_FT;
  return (
    Math.atan2(sample.altitudeFtMsl - thresholdCrossingAltitude, horizontalDistanceFt) *
    (180 / Math.PI)
  );
}

function getWindAngleToRunway(sample, runwayHeadingTrueDeg) {
  if (
    !Number.isFinite(sample.windFromTrueDeg) ||
    !Number.isFinite(runwayHeadingTrueDeg)
  ) {
    return null;
  }
  return ((sample.windFromTrueDeg - runwayHeadingTrueDeg + 540) % 360) - 180;
}

function formatSignedAngle(value) {
  if (!Number.isFinite(value)) {
    return "—";
  }
  const sign = value > 0 ? "+" : "";
  return `${sign}${formatMetric(value, "°", 1)}`;
}

function createWindCompass(data, sample, color) {
  const windAngle = getWindAngleToRunway(sample, data.runwayHeadingTrueDeg);
  if (
    !Number.isFinite(windAngle) ||
    !Number.isFinite(sample.windFromTrueDeg) ||
    !Number.isFinite(sample.windSpeedKts)
  ) {
    return null;
  }

  const compass = document.createElement("div");
  compass.className = "landing-flight-wind";
  const svg = createSvgElement("svg", {
    viewBox: "0 0 120 100",
    role: "img",
    "aria-label": `Wind from ${formatMetric(sample.windFromTrueDeg, "°", 1)} at ${formatMetric(sample.windSpeedKts, " kt", 1)}; ${formatSignedAngle(windAngle)} relative to runway`,
  });
  const runway = createSvgElement("rect", {
    x: 18,
    y: 42,
    width: 84,
    height: 16,
    rx: 3,
    class: "landing-flight-wind-runway",
  });
  const runwayCenterline = createSvgElement("line", {
    x1: 23,
    y1: 50,
    x2: 97,
    y2: 50,
    class: "landing-flight-wind-centerline",
  });
  const arrow = createSvgElement("g", {
    transform: `translate(60 50) rotate(${-windAngle})`,
    class: "landing-flight-wind-arrow",
    stroke: color,
    fill: color,
  });
  const title = createSvgElement("title");
  title.textContent =
    `Wind from ${formatMetric(sample.windFromTrueDeg, "°", 1)} at ${formatMetric(sample.windSpeedKts, " kt", 1)}; ${formatSignedAngle(windAngle)} relative to runway`;
  arrow.append(
    title,
    createSvgElement("line", { x1: 0, y1: 0, x2: 34, y2: 0 }),
    createSvgElement("path", { d: "M34 0 L25 -6 L25 6 Z" }),
  );
  svg.append(runway, runwayCenterline, arrow);

  const windCaption = document.createElement("p");
  windCaption.className = "landing-flight-wind-caption";
  windCaption.textContent =
    `From ${formatMetric(sample.windFromTrueDeg, "°", 1)} · ${formatMetric(sample.windSpeedKts, " kt", 1)}`;
  const angleCaption = document.createElement("p");
  angleCaption.className = "landing-flight-wind-angle";
  angleCaption.textContent = `${formatSignedAngle(windAngle)} relative to runway`;
  compass.append(svg, windCaption, angleCaption);
  return compass;
}

function renderFlightMetrics(flightSamples) {
  flightMetrics.replaceChildren();
  flightMetrics.hidden = flightSamples.length === 0;
  if (flightSamples.length === 0) {
    return;
  }

  const heading = document.createElement("h3");
  heading.className = "landing-flight-metrics-title";
  heading.textContent = "Aircraft metrics";
  flightMetrics.append(heading);

  flightSamples.forEach(({ data, profile, sample, colorIndex }) => {
    const card = document.createElement("section");
    card.className = "landing-flight-metrics-card";
    const flightHeading = document.createElement("h4");
    const flightDateTime =
      /^\d{8}$/.test(data.date ?? "") && /^\d{4}$/.test(data.time ?? "")
        ? `${data.date.slice(0, 4)}-${data.date.slice(4, 6)}-${data.date.slice(6, 8)} ${data.time.slice(0, 2)}:${data.time.slice(2, 4)}`
        : "";
    flightHeading.textContent = [
      data.aircraft || "Flight",
      data.departure && data.airport ? `${data.departure} → ${data.airport}` : data.airport,
      flightDateTime,
    ].filter(Boolean).join(" · ");
    flightHeading.title = profile.name;
    card.append(flightHeading);

    const metrics = document.createElement("dl");
    metrics.className = "landing-flight-metrics-list";
    const headingDegrees = Number.isFinite(sample.headingTrueDeg)
      ? ((sample.headingTrueDeg % 360) + 360) % 360
      : null;
    const values = [
      ["Altitude (ft MSL)", formatMetric(sample.altitudeFtMsl)],
      ["Speed (kts)", formatMetric(sample.speedKias)],
      ["Vertical speed (ft/min)", formatMetric(sample.verticalSpeedFpm)],
      ["Heading (°)", formatMetric(headingDegrees, "°")],
      [
        "Approach angle (°)",
        formatMetric(
          getApproachAngleDegrees(sample, data.runwayProfile.elevationFtMsl[0]),
          "°",
          1,
        ),
      ],
      ["Wind from (°)", formatMetric(sample.windFromTrueDeg, "°", 1)],
      ["Wind speed (kts)", formatMetric(sample.windSpeedKts, "", 1)],
      [
        "Wind angle to runway (°)",
        formatSignedAngle(getWindAngleToRunway(sample, data.runwayHeadingTrueDeg)),
      ],
    ];
    for (const [label, value] of values) {
      const term = document.createElement("dt");
      term.textContent = label;
      const description = document.createElement("dd");
      description.textContent = value;
      metrics.append(term, description);
    }
    card.append(metrics);
    const windCompass = createWindCompass(
      data,
      sample,
      FLIGHT_COLORS[colorIndex % FLIGHT_COLORS.length],
    );
    if (windCompass) {
      card.append(windCompass);
    }
    flightMetrics.append(card);
  });
}

function appendChartText(svg, x, y, text, attributes = {}) {
  const label = createSvgElement("text", { x, y, ...attributes });
  label.textContent = text;
  svg.append(label);
  return label;
}

function drawRunwayOverlay(svg, runway, x, yLateral) {
  const halfWidth = runway.runwayProfile.widthM / 2;
  const length = runway.runwayProfile.lengthM;
  const top = yLateral(halfWidth);
  const bottom = yLateral(-halfWidth);
  svg.append(
    createSvgElement("rect", {
      x: x(0),
      y: top,
      width: x(length) - x(0),
      height: bottom - top,
      class: "landing-runway-pavement",
    }),
  );

  const stripeLength = Math.min(30, length * 0.025);
  const stripeMargin = 6;
  const textOffset = stripeMargin + stripeLength + Math.min(55, length * 0.045);
  const stripeCount = Math.max(4, Math.floor(Math.round(runway.runwayProfile.widthM / 3.75) / 2) * 2);
  const stripeWidth = (halfWidth * 1.68) / (stripeCount * 1.65);
  for (let index = 0; index < stripeCount; index += 1) {
    const center = -halfWidth * 0.84 + (index / (stripeCount - 1)) * halfWidth * 1.68;
    for (const start of [stripeMargin, length - stripeMargin - stripeLength]) {
      const stripeTop = yLateral(center + stripeWidth / 2);
      svg.append(
        createSvgElement("rect", {
          x: x(start),
          y: stripeTop,
          width: x(start + stripeLength) - x(start),
          height: yLateral(center - stripeWidth / 2) - stripeTop,
          class: "landing-runway-marking",
        }),
      );
    }
  }

  if (length > 900) {
    const aimStart = Math.min(300, length * 0.18);
    const aimLength = Math.min(45, length * 0.03);
    const aimHalfWidth = halfWidth * 0.12;
    for (const start of [aimStart, length - aimStart - aimLength]) {
      for (const sign of [-1, 1]) {
        const center = sign * halfWidth * 0.48;
        const markTop = yLateral(center + aimHalfWidth);
        svg.append(
          createSvgElement("rect", {
            x: x(start),
            y: markTop,
            width: x(start + aimLength) - x(start),
            height: yLateral(center - aimHalfWidth) - markTop,
            class: "landing-runway-marking",
          }),
        );
      }
    }
  }

  const centerStart = textOffset + Math.min(45, length * 0.035);
  if (length > centerStart * 2) {
    svg.append(
      createSvgElement("line", {
        x1: x(centerStart),
        y1: yLateral(0),
        x2: x(length - centerStart),
        y2: yLateral(0),
        class: "landing-runway-centerline",
      }),
    );
  }

  for (const [direction, distance, rotation] of [
    [runway.runway, textOffset, -90],
    [runway.oppositeRunway, length - textOffset, 90],
  ]) {
    const labelX = x(distance);
    const labelY = yLateral(0);
    const label = appendChartText(svg, labelX, labelY, direction, {
      class: "landing-runway-number",
      "text-anchor": "middle",
      "dominant-baseline": "central",
    });
    label.setAttribute("transform", `rotate(${rotation} ${labelX} ${labelY})`);
  }
}

function drawComparisonChart(flights) {
  comparisonChart.replaceChildren();
  const hasTerrainProfile = flights.some(
    (flight) => flight.data.runwayProfileSource !== "flat",
  );
  runwayProfileToggle.disabled = !hasTerrainProfile;
  runwayProfileToggle.checked = hasTerrainProfile && runwayProfileEnabled;
  runwayProfileToggle.parentElement.classList.toggle(
    "is-disabled",
    !hasTerrainProfile,
  );
  runwayProfileToggle.parentElement.title = hasTerrainProfile
    ? ""
    : "Terrain runway profile unavailable; using a flat runway reference.";
  runwayProfileToggle.nextElementSibling.textContent = hasTerrainProfile
    ? "Real runway profile"
    : "Real runway profile unavailable";
  if (flights.length === 0) {
    flightScrubber.hidden = true;
    renderFlightMetrics([]);
    comparisonStatus.textContent = "Select at least one flight to display its approach.";
    comparisonStatus.hidden = false;
    return;
  }
  comparisonStatus.hidden = true;

  const width = 1000;
  const height = 520;
  const left = 78;
  const right = 28;
  const plotWidth = width - left - right;
  const upperTop = 42;
  const upperBottom = 247;
  const lowerTop = 318;
  const lowerBottom = 452;
  const terrainFlight = flights.find(
    (flight) => flight.data.runwayProfileSource !== "flat",
  );
  const referenceFlight =
    runwayProfileToggle.checked && terrainFlight ? terrainFlight : flights[0];
  const firstProfile = referenceFlight.data.runwayProfile;
  const thresholdElevationFtMsl = firstProfile.elevationFtMsl[0];
  const runwayElevations = runwayProfileToggle.checked
    ? firstProfile.elevationFtMsl
    : firstProfile.elevationFtMsl.map(() => firstProfile.elevationFtMsl[0]);
  const approachWindowM = selectedApproachWindowNm * 1852;
  const visibleFlights = flights.map((flight) => ({
    ...flight,
    samples: flight.data.samples.filter((sample) => sample.distanceM >= -approachWindowM),
  }));
  for (const flight of visibleFlights) {
    flight.approachSamples = flight.data.touchdown
      ? flight.samples.filter((sample) => sample.distanceM <= flight.data.touchdown.distanceM)
      : flight.samples;
  }
  flightScrubber.hidden = false;
  const samples = visibleFlights.flatMap((flight) => flight.samples);
  const xMin = -approachWindowM;
  const xMax = Math.max(
    firstProfile.lengthM,
    samples.reduce((maximum, sample) => Math.max(maximum, sample.distanceM), 0),
  ) + 180;
  let minimumAltitude = Infinity;
  let maximumAltitude = -Infinity;
  for (const elevation of runwayElevations) {
    minimumAltitude = Math.min(minimumAltitude, elevation);
    maximumAltitude = Math.max(maximumAltitude, elevation);
  }
  for (const sample of samples) {
    if (Number.isFinite(sample.altitudeFtMsl)) {
      minimumAltitude = Math.min(minimumAltitude, sample.altitudeFtMsl);
      maximumAltitude = Math.max(maximumAltitude, sample.altitudeFtMsl);
    }
  }
  const glidePathStartAltitudeFtMsl =
    thresholdElevationFtMsl +
    THRESHOLD_CROSSING_HEIGHT_FT +
    -xMin *
      METERS_TO_FEET *
      Math.tan((IDEAL_APPROACH_ANGLE_DEG * Math.PI) / 180);
  maximumAltitude = Math.max(maximumAltitude, glidePathStartAltitudeFtMsl);
  const altitudeMin = Math.floor((minimumAltitude - 25) / 50) * 50;
  const altitudeMax = Math.ceil((maximumAltitude + 35) / 50) * 50;
  const lateralMax =
    Math.ceil(
      samples.reduce(
        (maximum, sample) => Math.max(maximum, Math.abs(sample.lateralOffsetM)),
        firstProfile.widthM / 2 + 5,
      ) / 5,
    ) * 5;
  const x = (distanceM) => left + ((distanceM - xMin) / (xMax - xMin)) * plotWidth;
  const yAltitude = (altitude) =>
    upperBottom - ((altitude - altitudeMin) / (altitudeMax - altitudeMin)) * (upperBottom - upperTop);
  const yLateral = (offset) =>
    lowerBottom - ((offset + lateralMax) / (2 * lateralMax)) * (lowerBottom - lowerTop);
  const svg = createSvgElement("svg", {
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": `Approach comparison for runway ${selectedRunway}`,
  });

  const runwayProfileLabel = runwayProfileToggle.checked ? "real runway profile" : "flat runway profile";
  appendChartText(svg, left, 25, `Altitude profile · RWY ${selectedRunway} · ${runwayProfileLabel}`, {
    class: "landing-chart-title",
  });
  appendChartText(svg, left, 298, "Lateral alignment", {
    class: "landing-chart-title",
  });

  for (let tick = 0; tick <= 5; tick += 1) {
    const fraction = tick / 5;
    const tickX = left + fraction * plotWidth;
    const distanceNm = ((xMin + fraction * (xMax - xMin)) / 1852).toFixed(1);
    for (const [top, bottom] of [[upperTop, upperBottom], [lowerTop, lowerBottom]]) {
      svg.append(
        createSvgElement("line", {
          x1: tickX,
          y1: top,
          x2: tickX,
          y2: bottom,
          class: "landing-chart-grid",
        }),
      );
    }
    appendChartText(svg, tickX, lowerBottom + 20, distanceNm, {
      class: "landing-chart-tick",
      "text-anchor": "middle",
    });
  }

  for (let tick = 0; tick <= 4; tick += 1) {
    const altitude = altitudeMin + (tick / 4) * (altitudeMax - altitudeMin);
    const tickY = yAltitude(altitude);
    svg.append(
      createSvgElement("line", {
        x1: left,
        y1: tickY,
        x2: width - right,
        y2: tickY,
        class: "landing-chart-grid",
      }),
    );
    appendChartText(svg, left - 10, tickY + 4, `${Math.round(altitude)}`, {
      class: "landing-chart-tick",
      "text-anchor": "end",
    });
    const offset = -lateralMax + (tick / 4) * lateralMax * 2;
    const lateralY = yLateral(offset);
    svg.append(
      createSvgElement("line", {
        x1: left,
        y1: lateralY,
        x2: width - right,
        y2: lateralY,
        class: "landing-chart-grid",
      }),
    );
    appendChartText(svg, left - 10, lateralY + 4, `${Math.round(offset)}`, {
      class: "landing-chart-tick",
      "text-anchor": "end",
    });
  }

  for (const [top, bottom] of [[upperTop, upperBottom], [lowerTop, lowerBottom]]) {
    svg.append(
      createSvgElement("line", {
        x1: left,
        y1: top,
        x2: left,
        y2: bottom,
        class: "landing-chart-axis",
      }),
      createSvgElement("line", {
        x1: left,
        y1: bottom,
        x2: width - right,
        y2: bottom,
        class: "landing-chart-axis",
      }),
    );
  }

  if (runwayOverlayToggle.checked) {
    drawRunwayOverlay(svg, referenceFlight.data, x, yLateral);
  }

  const thresholdX = x(0);
  for (const [top, bottom] of [[upperTop, upperBottom], [lowerTop, lowerBottom]]) {
    svg.append(
      createSvgElement("line", {
        x1: thresholdX,
        y1: top,
        x2: thresholdX,
        y2: bottom,
        class: "landing-chart-threshold",
      }),
    );
  }
  appendChartText(svg, thresholdX + 5, upperTop + 12, "THR", {
    class: "landing-chart-tick",
  });
  appendChartText(svg, left + plotWidth / 2, height - 12, "Distance from threshold (NM)", {
    class: "landing-chart-axis-label",
    "text-anchor": "middle",
  });
  const altitudeAxisLabel = appendChartText(svg, 18, (upperTop + upperBottom) / 2, "Altitude (ft MSL)", {
    class: "landing-chart-axis-label",
    "text-anchor": "middle",
  });
  altitudeAxisLabel.setAttribute("transform", `rotate(-90 18 ${(upperTop + upperBottom) / 2})`);
  const lateralAxisLabel = appendChartText(svg, 18, (lowerTop + lowerBottom) / 2, "Offset (m)", {
    class: "landing-chart-axis-label",
    "text-anchor": "middle",
  });
  lateralAxisLabel.setAttribute("transform", `rotate(-90 18 ${(lowerTop + lowerBottom) / 2})`);

  const runwayPoints = firstProfile.distanceM
    .map((distance, index) => `${x(distance)},${yAltitude(runwayElevations[index])}`)
    .join(" ");
  svg.append(
    createSvgElement("polyline", {
      points: runwayPoints,
      class: "landing-chart-runway",
    }),
  );
  const glidePathDistanceM = xMin / 2;
  const glidePathLabelAltitudeFtMsl =
    thresholdElevationFtMsl +
    THRESHOLD_CROSSING_HEIGHT_FT +
    -glidePathDistanceM *
      METERS_TO_FEET *
      Math.tan((IDEAL_APPROACH_ANGLE_DEG * Math.PI) / 180);
  svg.append(
    createSvgElement("polyline", {
      points: [
        `${x(xMin)},${yAltitude(glidePathStartAltitudeFtMsl)}`,
        `${x(0)},${yAltitude(thresholdElevationFtMsl + THRESHOLD_CROSSING_HEIGHT_FT)}`,
      ].join(" "),
      class: "landing-chart-glide-path",
      "aria-label": "3 degree approach path, crossing 50 feet above the runway threshold",
    }),
  );
  appendChartText(
    svg,
    x(glidePathDistanceM) + 8,
    yAltitude(glidePathLabelAltitudeFtMsl) - 8,
    `${IDEAL_APPROACH_ANGLE_DEG}° glide path`,
    { class: "landing-chart-glide-path-label" },
  );

  const flightSamples = [];
  visibleFlights.forEach(
    ({ data, profile, samples: visibleSamples, approachSamples, colorIndex }) => {
      const color = FLIGHT_COLORS[colorIndex % FLIGHT_COLORS.length];
      const altitudePoints = visibleSamples
        .filter((sample) => Number.isFinite(sample.altitudeFtMsl))
        .map((sample) => `${x(sample.distanceM)},${yAltitude(sample.altitudeFtMsl)}`)
        .join(" ");
      const lateralPoints = visibleSamples
        .map((sample) => `${x(sample.distanceM)},${yLateral(sample.lateralOffsetM)}`)
        .join(" ");
      svg.append(
        createSvgElement("polyline", {
          points: altitudePoints,
          class: "landing-chart-flight",
          stroke: color,
        }),
        createSvgElement("polyline", {
          points: lateralPoints,
          class: "landing-chart-flight",
          stroke: color,
        }),
      );

      if (data.touchdown) {
        svg.append(
          createSvgElement("circle", {
            cx: x(data.touchdown.distanceM),
            cy: yAltitude(data.touchdown.altitudeFtMsl),
            r: 4.5,
            class: "landing-chart-touchdown",
            fill: color,
          }),
          createSvgElement("circle", {
            cx: x(data.touchdown.distanceM),
            cy: yLateral(data.touchdown.lateralOffsetM),
            r: 4.5,
            class: "landing-chart-touchdown",
            fill: color,
          }),
        );
      }

      if (approachSamples.length > 0) {
        const sampleIndex = Math.round(approachProgress * (approachSamples.length - 1));
        const sample = approachSamples[sampleIndex];
        flightSamples.push({ data, profile, sample, colorIndex });
        if (Number.isFinite(sample.altitudeFtMsl)) {
          const altitudeMarker = createSvgElement("path", {
            d: TOP_VIEW_AIRCRAFT_PATH,
            transform: `translate(${x(sample.distanceM)} ${yAltitude(sample.altitudeFtMsl)}) rotate(90) scale(2)`,
            class: "landing-aircraft-marker",
            "aria-label": `${data.aircraft} position on altitude profile`,
          });
          svg.append(altitudeMarker);
        }
        const headingDifference =
          Number.isFinite(sample.headingTrueDeg) &&
          Number.isFinite(data.runwayHeadingTrueDeg)
            ? ((sample.headingTrueDeg - data.runwayHeadingTrueDeg + 540) % 360) - 180
            : 0;
        const lateralMarker = createSvgElement("path", {
          d: TOP_VIEW_AIRCRAFT_PATH,
          transform: `translate(${x(sample.distanceM)} ${yLateral(sample.lateralOffsetM)}) rotate(${90 - headingDifference}) scale(2)`,
          class: "landing-aircraft-marker",
          "aria-label": `${data.aircraft} position on lateral profile`,
        });
        svg.append(lateralMarker);
      }
    },
  );

  comparisonChart.append(svg);
  renderFlightMetrics(flightSamples);
}

function renderFlightFilters(flights) {
  const coloredFlights = flights.map((flight, colorIndex) => ({ ...flight, colorIndex }));
  selectedComparisonFlights = coloredFlights;
  landingFlightFilters.replaceChildren();
  landingFlightFilters.hidden = coloredFlights.length < 2;
  coloredFlights.forEach(({ profile, data }, index) => {
    const label = document.createElement("label");
    label.className = "landing-flight-option";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = true;
    checkbox.style.accentColor = FLIGHT_COLORS[coloredFlights[index].colorIndex % FLIGHT_COLORS.length];
    const aircraft = data.aircraft || "Unknown aircraft";
    const route = data.departure ? `${data.departure} → ${data.airport}` : data.airport;
    const formattedDate = /^\d{8}$/.test(data.date ?? "")
      ? `${data.date.slice(0, 4)}-${data.date.slice(4, 6)}-${data.date.slice(6, 8)}`
      : data.date;
    const formattedTime = /^\d{4}$/.test(data.time ?? "")
      ? `${data.time.slice(0, 2)}:${data.time.slice(2, 4)}`
      : data.time;
    label.append(checkbox);
    const text = document.createElement("span");
    const flightTime = [formattedDate, formattedTime].filter(Boolean).join(" ");
    text.textContent = `${flightTime ? `${flightTime} · ` : ""}${aircraft} · ${route}`;
    label.append(text);
    label.title = profile.name;
    checkbox.addEventListener("change", () => {
      selectedComparisonFlights = [...landingFlightFilters.querySelectorAll("input:checked")]
        .map((input) => coloredFlights[Number(input.dataset.flightIndex)]);
      drawComparisonChart(selectedComparisonFlights);
    });
    checkbox.dataset.flightIndex = String(index);
    landingFlightFilters.append(label);
  });
  drawComparisonChart(coloredFlights);
}

async function renderProfiles(airport) {
  const requestId = ++profileRequestId;
  chartControls.hidden = true;
  flightScrubber.hidden = true;
  selectedComparisonFlights = [];
  comparisonError.hidden = true;
  comparisonError.textContent = "";
  comparisonChart.replaceChildren();
  renderFlightMetrics([]);
  landingFlightFilters.replaceChildren();
  landingFlightFilters.hidden = true;
  profileGrid.replaceChildren();
  const imageProfiles = selectedRunway === null
    ? []
    : airport.profiles.filter((profile) => getProfileRunway(profile) === selectedRunway);
  for (const profile of imageProfiles) {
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

  const hasProfiles = imageProfiles.length > 0;
  emptyState.hidden = hasProfiles;
  imageHeading.hidden = !hasProfiles;
  emptyTitle.textContent = selectedRunway === null
    ? "Runway data unavailable"
    : `No landing profiles available for RWY ${selectedRunway}`;
  emptyDescription.textContent = selectedRunway === null
    ? `No runway-direction data has been generated for ${airport.icao}.`
    : `No landing profiles for ${airport.icao} on runway ${selectedRunway} have been published.`;
  resultsDescription.textContent = selectedRunway === null
    ? `No runway directions are available for ${airport.icao}.`
    : `${imageProfiles.length.toLocaleString()} landing profile ${imageProfiles.length === 1 ? "image" : "images"} available for runway ${selectedRunway} at ${airport.icao}.`;

  const dataProfiles = imageProfiles.filter((profile) => typeof profile.dataSrc === "string");
  if (dataProfiles.length === 0) {
    comparisonStatus.textContent = imageProfiles.length > 0
      ? "Interactive approach data is not available for these older profiles."
      : `No approach data is available for RWY ${selectedRunway ?? "—"}.`;
    comparisonStatus.hidden = false;
    return;
  }

  comparisonStatus.textContent = "Loading approach comparison data…";
  comparisonStatus.hidden = false;
  try {
    const flights = await Promise.all(
      dataProfiles.map(async (profile) => {
        const dataUrl = new URL(`./${profile.dataSrc}`, document.baseURI);
        if (profile.dataVersion) {
          dataUrl.searchParams.set("v", profile.dataVersion);
        }
        const data = await fetchJson(dataUrl.href, "Landing approach data");
        if (!isValidLandingData(data, airport.icao, selectedRunway)) {
          throw new Error(`Invalid approach data for ${profile.name}.`);
        }
        return { profile, data };
      }),
    );
    if (requestId !== profileRequestId) {
      return;
    }
    chartControls.hidden = false;
    renderFlightFilters(flights);
  } catch (error) {
    if (requestId !== profileRequestId) {
      return;
    }
    comparisonStatus.hidden = true;
    comparisonError.textContent =
      `${error instanceof Error ? error.message : "Unexpected error"} Check that landing approach data is published.`;
    comparisonError.hidden = false;
  }
}

runwayOverlayToggle.addEventListener("change", () => {
  drawComparisonChart(selectedComparisonFlights);
});

runwayProfileToggle.addEventListener("change", () => {
  runwayProfileEnabled = runwayProfileToggle.checked;
  drawComparisonChart(selectedComparisonFlights);
});

flightPosition.addEventListener("input", () => {
  approachProgress = Number(flightPosition.value) / 100;
  flightPositionValue.value = `${flightPosition.value}%`;
  flightPosition.setAttribute(
    "aria-valuetext",
    `${flightPosition.value}% from approach start to touchdown`,
  );
  drawComparisonChart(selectedComparisonFlights);
});

for (const button of approachWindowFilters.querySelectorAll("[data-approach-window]")) {
  button.addEventListener("click", () => {
    selectedApproachWindowNm = Number(button.dataset.approachWindow);
    for (const windowButton of approachWindowFilters.querySelectorAll("[data-approach-window]")) {
      const active = windowButton === button;
      windowButton.classList.toggle("is-active", active);
      windowButton.setAttribute("aria-pressed", String(active));
    }
    drawComparisonChart(selectedComparisonFlights);
  });
}

function selectAirport(airport) {
  selectedRunway = null;
  profileRequestId += 1;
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

    if (manifest.version !== 3 || !Array.isArray(manifest.airports)) {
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
        if (
          profile.dataSrc !== undefined &&
          (typeof profile.dataSrc !== "string" ||
            !profile.dataSrc.startsWith(`data/landings/${airport.icao}/`) ||
            !profile.dataSrc.endsWith("_landing_data.json"))
        ) {
          throw new Error(`The landing profile index contains invalid approach data for ${airport.icao}.`);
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
