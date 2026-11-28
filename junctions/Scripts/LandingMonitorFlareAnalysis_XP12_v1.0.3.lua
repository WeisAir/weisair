------------------------------------------------------------------------------
-- Landing Monitor for X-Plane 12 - Version 1.0.3
-- FlyWithLua NG landing analysis and runway-performance monitor.
-- Includes Flare and Rollout Analysis from 50 ft radio altitude through
-- touchdown and the subsequent runway ground roll.
--
-- Installation and operating instructions are provided in the separate
-- DESCRIPTION and USER MANUAL files.
------------------------------------------------------------------------------

----------------------------------------------------------------------
-- CHANGELOG
----------------------------------------------------------------------
-- Version 1.0.3
--
-- This release consolidates the validated Version 1.0.3 development branch
-- into one official update relative to Version 1.0.2.
--
-- FLARE AND PRE-FLARE DETECTION
--
-- - Replaced the Version 1.0.2 fixed joystick/pitch flare criteria with a
--   post-touchdown analysis based only on the filtered longitudinal joystick
--   deflection recorded below approximately 50 ft AGL.
--
-- - The complete pre-touchdown history is retained. The filtered derivative is
--   scanned chronologically to identify every ascending phase beginning at an
--   interpolated derivative zero.
--
-- - FLARE is the first ascending phase whose peak exceeds 80 percent of the
--   maximum positive filtered joystick deflection for that landing.
--
-- - PRE-FLARE is the last earlier ascending phase whose peak exceeds 50 percent
--   of the same landing-specific maximum. No absolute joystick-deflection
--   threshold, pitch response, vertical speed or angle of attack is used to
--   qualify either phase.
--
-- - After the FLARE phase is selected, the reported onset is refined using a
--   fully relative slope gate: at least 25 percent of the maximum positive
--   slope of that phase, sustained for 0.15 second. The latest derivative zero
--   within the preceding 0.40 second is preferred; otherwise the interpolated
--   slope-threshold crossing is used. A phase-zero fallback preserves a valid
--   detection if the refined onset cannot be confirmed.
--
-- - The score-distance start remains FLARE when no PRE-FLARE exists. When both
--   markers exist, the score-distance start is the midpoint of the flown path
--   between PRE-FLARE and FLARE. The physical FLARE-to-touchdown distance is
--   still displayed and logged separately.
--
-- FLARE AND ROLLOUT ANALYSIS DISPLAY
--
-- - Added PRE-FLARE, FLARE and TOUCHDOWN markers and landing-specific detector
--   diagnostics to the completed analysis.
--
-- - The longitudinal joystick graph now shows only the filtered detector
--   signal. Its scale, MIN/MID/MAX values and sample count all use that same
--   filtered series.
--
-- - Vertical speed and filtered joystick data stop at touchdown. Aircraft pitch
--   and radio altitude continue to touchdown plus 2.0 seconds. Lateral
--   deviation remains a touchdown-to-rollout graph ending at 30 kt or at a
--   confirmed rapid runway exit.
--
-- - Added the script version to the Compact Real-Time HUD, Landing Monitor and
--   Flare & Rollout Analysis titles and content.
--
-- RUNWAY DATABASE AND CENTERLINE SEARCH
--
-- - Runway database rebuilding now follows enabled SCENERY_PACK entries in
--   scenery_packs.ini from highest to lowest priority. The first apt.dat that
--   provides physical runway data for an airport owns that airport; lower-
--   priority duplicate airport definitions are ignored.
--
-- - Disabled scenery packs are ignored. Global Airports and the default apt.dat
--   are used only as fallbacks. The accepted apt.dat source path and priority
--   are stored for touchdown diagnostics.
--
-- - Introduced runway-cache format Version 2. Older cache formats are rejected
--   and rebuilt automatically.
--
-- - Added a geographic runway index. At touchdown, only nearby spatial buckets
--   are considered and no more than 24 candidates receive the exact point-to-
--   runway-segment calculation. The worldwide runway list is no longer scanned
--   at first contact.
--
-- LANDING SCORE AND QUALITY
--
-- - Landing Quality is now classified from Peak G captured during the existing
--   0.75-second contact window. Landing rate remains displayed and logged but
--   no longer determines the quality label or creates a score penalty.
--
-- - The score now contains four maximum penalties:
--     centerline deviation             30 points
--     score distance to touchdown      25 points
--     crab angle beyond wind allowance 20 points
--     touchdown load based on Peak G   25 points
--
-- - Centerline deviation receives full credit inside +/-1.0 m. Beyond that
--   allowance, the penalty is 2 points per additional metre, capped at 30.
--   A missing runway reference retains the 15-point fallback penalty.
--
-- - Crab angle receives full credit inside a crosswind-dependent allowance:
--     +/-1 degree below 5 kt crosswind
--     +/-2 degrees from 5 through 15 kt crosswind
--     +/-3 degrees above 15 kt crosswind
--   Only excess crab is penalized at 2.5 points per degree, capped at 20.
--
-- - Peak G receives full credit through 1.10 g. The touchdown-load penalty then
--   increases linearly to its 25-point maximum at 2.00 g.
--
-- LOGGING, WINDOWS AND MAINTENANCE
--
-- - CSV output uses the LandingLog_v9 schema, including PRE-FLARE data,
--   score-distance start data and Peak-G-based Landing Quality.
--
-- - Strengthened the optional parking-brake automatic display with a latched
--   trigger, deferred non-persistent window requests and repeated attempts
--   until both result-window handles are confirmed.
--
-- - Retained Version 1.0.2 independent window controls, persistent display
--   settings, closed startup behavior, crash-safe deferred window management,
--   aerodynamic calculations, touchdown capture and rollout-exit detection.
--
-- - Removed obsolete detector state, labels, helper functions and constants
--   from superseded experimental algorithms. Required FlyWithLua callback
--   parameters and global callback symbols are retained.
--
-- Version 1.0.2
--
-- - Added finalized airport/runway identification and metre/feet labeling in
--   Flare & Rollout Analysis.
--
-- - Added independent visibility controls for the Compact Real-Time HUD,
--   Landing Monitor and Flare & Rollout Analysis windows.
--
-- - Added persistent UI configuration, closed startup behavior and the optional
--   parking-brake post-landing display.
--
-- - Deferred floating-window operations to the flight loop to avoid unsafe
--   create/destroy calls from active ImGui callbacks.
--
-- Version 1.0.1
--
-- - Corrected the HUD Thrust/Drag calculation by resolving aerodynamic forces
--   in the flight-path reference frame and synchronizing force filtering.
--
-- Version 1.0
--
-- - Initial public release.
--
LANDING_MONITOR_VERSION = "1.0.3"

----------------------------------------------------------------------
-- AUTOMATIC RUNWAY DETECTION
----------------------------------------------------------------------

local RUNWAY_DETECTION_MAX_DISTANCE_M = 300.0
local RUNWAY_CACHE_FILENAME = "LandingMonitor_Runways.cache"
local RUNWAY_CACHE_FORMAT_VERSION = 2
local RUNWAY_SPATIAL_CELL_DEG = 0.05
local RUNWAY_EXACT_CANDIDATE_LIMIT = 24
local RUNWAY_TRACK_ALIGNMENT_LIMIT_DEG = 45.0

local runway_database = {}
local runway_spatial_index = {}
local runway_spatial_cell_count = 0
local runway_database_ready = false
local runway_database_status = "Not loaded"

local detected_airport_icao = ""
local detected_runway_name = ""
local detected_runway_heading_deg = nil
local detected_runway = nil

----------------------------------------------------------------------
-- DATAREFS
----------------------------------------------------------------------

-- Aircraft mass used to estimate vertical impact energy.
dataref("aircraft_total_mass_kg", "sim/flightmodel/weight/m_total", "readonly")

-- Aircraft force components, expressed in Newtons.
-- X-Plane uses signed aircraft-axis forces, so the HUD normalizes the
-- magnitudes for an easier aerodynamic balance display.
dataref("lr_force_axial_prop_n", "sim/flightmodel/forces/faxil_prop", "readonly")
dataref("lr_force_axial_aero_n", "sim/flightmodel/forces/faxil_aero", "readonly")
dataref("lr_force_normal_aero_n", "sim/flightmodel/forces/fnrml_aero", "readonly")

local STANDARD_GRAVITY_MPS2 = 9.80665

dataref("lr_on_ground", "sim/flightmodel/failures/onground_any", "readonly")
dataref("lr_local_vy", "sim/flightmodel/position/local_vy", "readonly")
dataref("lr_g_normal", "sim/flightmodel2/misc/gforce_normal", "readonly")
dataref("lr_time", "sim/time/total_running_time_sec", "readonly")

dataref("lr_pitch", "sim/flightmodel/position/theta", "readonly")
dataref("lr_roll", "sim/flightmodel/position/phi", "readonly")
dataref("lr_heading_true", "sim/flightmodel/position/psi", "readonly")
dataref("lr_ground_track_true", "sim/flightmodel/position/hpath", "readonly")
dataref("lr_ias", "sim/flightmodel/position/indicated_airspeed", "readonly")
dataref("lr_tas_mps", "sim/flightmodel/position/true_airspeed", "readonly")
dataref("lr_aoa_deg", "sim/flightmodel2/misc/AoA_angle_degrees", "readonly")

-- Three-axis acceleration in the aircraft reference frame, expressed in G.
-- X = axial (forward/back), Y = side (left/right), Z = normal (up/down).
dataref("lr_g_axial", "sim/flightmodel2/misc/gforce_axil", "readonly")
dataref("lr_g_side", "sim/flightmodel2/misc/gforce_side", "readonly")
-- lr_g_normal is declared above and remains the reference for touchdown Peak G.

dataref("lr_latitude", "sim/flightmodel/position/latitude", "readonly")
dataref("lr_longitude", "sim/flightmodel/position/longitude", "readonly")
dataref("lr_agl_m", "sim/flightmodel/position/y_agl", "readonly")
dataref("lr_groundspeed_mps", "sim/flightmodel/position/groundspeed", "readonly")

-- Flare and rollout analysis datarefs.
-- Radio altitude is captured from 50 ft RA and displayed through touchdown
-- plus the configured post-touchdown analysis interval.
dataref("lr_radio_altitude_ft", "sim/cockpit2/gauges/indicators/radio_altimeter_height_ft_pilot", "readonly")
dataref("lr_yoke_pitch_ratio", "sim/joystick/yoke_pitch_ratio", "readonly")

-- Parking-brake position used to open the post-landing analysis windows.
-- X-Plane reports this control as a ratio from 0.0 (released) to 1.0 (fully set).
dataref("lr_parking_brake_ratio", "sim/flightmodel/controls/parkbrake", "readonly")
-- Compatibility fallback. Some aircraft expose the cockpit control ratio
-- more reliably than the flight-model parkbrake dataref.
dataref(
    "lr_parking_brake_ratio_cockpit",
    "sim/cockpit2/controls/parking_brake_ratio",
    "readonly"
)

----------------------------------------------------------------------
-- CONSTANTS AND TUNING
----------------------------------------------------------------------

local MPS_TO_FPM = 196.850394
local AIRBORNE_ARM_DELAY = 3.0
local G_CAPTURE_TIME = 0.75 -- seconds after first touchdown; sampled every frame
local CONTACT_CONFIRM_TIME = 0.08
local BOUNCE_MAX_AIR_TIME = 2.0
local ACCEL_FILTER_ALPHA = 0.18 -- lower = smoother display
local AXIAL_G_SIGN = -1.0 -- set to -1.0 only if an aircraft reports the axis reversed

-- AoA and crab angle are not meaningful when the aircraft is stationary.
-- Below this ground-speed threshold, and only while on the ground, the HUD
-- displays "--" instead of rapidly changing values. This affects display
-- only; landing calculations and recorded touchdown values are unchanged.
local HUD_GROUND_ANGLE_MIN_GROUNDSPEED_KT = 1.0

local M_TO_FT = 3.280839895
local MPS_TO_KT = 1.943844492
local FLARE_MAX_AGL_M = 15.0

-- Keep the complete final-approach history recorded below approximately
-- 50 ft AGL until the first touchdown frame. No fixed elapsed-time window is
-- applied, because an early PRE-FLARE must retain its preceding derivative
-- zero even when the descent from 50 ft to touchdown lasts more than 8 s.

-- SIMPLIFIED PEAK-FRACTION FLARE DETECTION
--
-- The complete longitudinal joystick history is analysed after touchdown.
-- The signal is lightly filtered, its derivative is calculated, and every
-- transition from a non-positive derivative to a positive derivative starts
-- one ascending phase.
--
-- The positive maximum joystick deflection reached before touchdown is the
-- only amplitude reference for the landing:
--
--     FLARE threshold     = 80% of the approach maximum
--     PRE-FLARE threshold = 50% of the approach maximum
--
-- These fractions are dimensionless and automatically adapt to aircraft and
-- controller sensitivity. FLARE is the first ascending phase exceeding the
-- 80-percent threshold. PRE-FLARE is the last earlier phase exceeding the
-- 50-percent threshold.
--
-- After the FLARE phase is selected, its reported onset is refined from the
-- first sustained derivative reaching 25 percent of that phase's maximum
-- positive slope. A derivative zero up to 0.40 s before that confirmed rise is
-- preferred; otherwise the marker is placed at the interpolated slope crossing.
FLARE_FILTER_HALF_WINDOW_S = 0.12
FLARE_ASCENT_END_CONFIRM_S = 0.10
FLARE_MAIN_PEAK_FRACTION = 0.80
PREFLARE_PEAK_FRACTION = 0.50
FLARE_EFFECTIVE_SLOPE_FRACTION = 0.25
FLARE_EFFECTIVE_SLOPE_CONFIRM_S = 0.15
FLARE_EFFECTIVE_ZERO_LOOKBACK_S = 0.40
FLARE_MIN_TECHNICAL_SAMPLES = 3

local FLARE_RESET_AGL_M = 30.0
local WIND_HISTORY_SECONDS = 30.0

-- LANDING SCORE TUNING
--
-- The score keeps its original four operational priorities while touchdown
-- quality is now represented only by Peak G. Vertical speed remains an
-- analytical value and does not create a separate score penalty.
SCORE_CENTERLINE_FULL_CREDIT_M = 1.0
SCORE_CENTERLINE_PENALTY_PER_M = 2.0
SCORE_CENTERLINE_MAX_PENALTY = 30.0
SCORE_CENTERLINE_UNAVAILABLE_PENALTY = 15.0

SCORE_CRAB_LOW_CROSSWIND_LIMIT_KT = 5.0
SCORE_CRAB_HIGH_CROSSWIND_LIMIT_KT = 15.0
SCORE_CRAB_LOW_ALLOWANCE_DEG = 1.0
SCORE_CRAB_MEDIUM_ALLOWANCE_DEG = 2.0
SCORE_CRAB_HIGH_ALLOWANCE_DEG = 3.0
SCORE_CRAB_PENALTY_PER_DEG = 2.5
SCORE_CRAB_MAX_PENALTY = 20.0

SCORE_TOUCHDOWN_LOAD_FULL_CREDIT_G = 1.10
SCORE_TOUCHDOWN_LOAD_MAX_PENALTY_G = 2.00
SCORE_TOUCHDOWN_LOAD_MAX_PENALTY = 25.0

-- Peak-G bands used only for the qualitative Landing Quality label.
LANDING_QUALITY_VERY_SMOOTH_MAX_G = 1.10
LANDING_QUALITY_SMOOTH_MAX_G = 1.20
LANDING_QUALITY_GOOD_MAX_G = 1.35
LANDING_QUALITY_FIRM_MAX_G = 1.50
LANDING_QUALITY_HARD_MAX_G = 1.75

-- Flare Analysis recorder. Samples are kept in memory until the next approach.
-- These capture settings remain at chunk scope to preserve compatibility with
-- FlyWithLua's Lua 5.1 environment and callback-by-name architecture.
FLARE_GRAPH_START_RA_FT = 50.0
FLARE_GRAPH_RESET_RA_FT = 70.0
FLARE_GRAPH_SAMPLE_INTERVAL_S = 0.05 -- 20 Hz
FLARE_GRAPH_MAX_SAMPLES = 2400

-- Pitch and radio-altitude graphs extend briefly after touchdown. The
-- filtered joystick detector signal and vertical speed end at touchdown because
-- post-contact values do not participate in airborne flare detection. Lateral
-- deviation remains a separate rollout-only graph.
FLARE_GRAPH_POST_TOUCHDOWN_SECONDS = 2.0

-- ROLLOUT ANALYSIS TUNING
--
-- Recording normally continues until groundspeed reaches 30 kt.
-- A high-speed runway exit may occur well above 30 kt, so the recorder can
-- stop earlier when it detects a sustained turn away from the runway centerline.
--
-- EXIT_MIN_OFFSET_M:
--     Minimum absolute distance from the runway centerline before an exit
--     can be considered. This avoids reacting to small steering corrections.
--
-- EXIT_MIN_RATE_MPS:
--     Minimum rate at which the absolute lateral deviation must increase.
--     The value is evaluated from consecutive 20 Hz samples.
--
-- EXIT_CONFIRM_TIME_S:
--     The rapid outward movement must remain valid for this duration.
--     A short transient therefore does not terminate the recording.
--
-- EXIT_TRIM_MARGIN_S:
--     Once a runway exit is confirmed, samples are removed back to slightly
--     before the detected turn. This keeps the rollout graph focused on
--     centerline tracking and excludes most of the taxiway turn.
ROLLOUT_GRAPH_STOP_GROUNDSPEED_KT = 30.0
ROLLOUT_EXIT_MIN_OFFSET_M = 8.0
ROLLOUT_EXIT_MIN_RATE_MPS = 3.5
ROLLOUT_EXIT_CONFIRM_TIME_S = 0.80
ROLLOUT_EXIT_TRIM_MARGIN_S = 0.50

-- Visual compression applied only to the plotted lateral-deviation curve.
-- A value of 0.10 draws a real 1.0 m deviation with one tenth of its normal
-- visual amplitude. Numerical graph labels report the actual value in metres
-- and the equivalent value in feet. Calculations, scoring and CSV values remain
-- in actual metres.
ROLLOUT_GRAPH_VISUAL_SCALE = 0.10

-- Aerodynamic-force display smoothing.
--
-- Lift and Drag are resolved directly from X-Plane's aerodynamic body-axis
-- force components. Thrust is projected onto the same flight-path axis.
-- All three values use the same exponential filter and the same 5 Hz display
-- update, keeping the T/D ratio temporally consistent.
FORCE_FILTER_ALPHA = 0.04
FORCE_DISPLAY_INTERVAL_S = 0.20
trajectory_filtered_lift_kn = 0.0
trajectory_filtered_thrust_kn = 0.0
trajectory_filtered_drag_kn = 0.0
trajectory_displayed_lift_kn = 0.0
trajectory_displayed_thrust_kn = 0.0
trajectory_displayed_drag_kn = 0.0
trajectory_force_last_display_time = nil
trajectory_force_filter_initialized = false

----------------------------------------------------------------------
-- INTERNAL STATE
----------------------------------------------------------------------

local previous_time = nil
local previous_vy = nil
local previous_on_ground = true

local airborne_since = nil
local armed = false

local candidate_active = false
local candidate_time = 0.0
local touchdown_candidate_fpm = 0.0

local touchdown_pitch = 0.0
local touchdown_roll = 0.0
local touchdown_aoa = 0.0
local touchdown_ias = 0.0
local touchdown_crab = 0.0
local touchdown_centerline = 0.0
local touchdown_groundspeed_kt = 0.0
local touchdown_heading_error = 0.0
local touchdown_track_error = 0.0
local touchdown_distance_from_threshold_m = 0.0

local flare_active = false
local flare_start_time = nil
local flare_start_agl_m = 0.0
local flare_start_vspeed_fpm = 0.0
local flare_start_ias_kt = 0.0
local flare_start_pitch_deg = 0.0
local flare_distance_m = 0.0
-- Distance used only by the Landing Score. It starts at FLARE when there is no
-- PRE-FLARE, or halfway along the flown path between PRE-FLARE and FLARE.
flare_score_distance_m = 0.0
score_distance_start_agl_m = 0.0
score_distance_start_mode = "FLARE"
local flare_detection_history = {}

-- Optional preparatory pull detected before the main flare. These globals are
-- kept outside the local-variable budget of FlyWithLua's Lua 5.1 main chunk.
preflare_active = false
preflare_start_time = nil
preflare_start_agl_m = 0.0
preflare_peak_joystick_percent = 0.0
preflare_peak_fraction_of_maximum = 0.0
preflare_distance_m = 0.0

-- Flare detection is performed from the complete approach history at
-- touchdown; no provisional real-time candidate state is required.

local bounce_count = 0
local wind_history = {}
local max_wind_speed_30s = 0.0

local landing_active = false
local first_touch_time = 0.0
local first_touch_fpm = 0
local peak_g = 0.0
local peak_g_capture_end_time = nil
local bounce_airborne_since = nil

local result_ready = false
local result_fpm = 0
local result_vertical_impact_energy_j = 0.0
local result_vertical_impact_energy_kj = 0.0
local result_g = 0.0
local result_pitch = 0.0
local result_roll = 0.0
local result_aoa = 0.0
local result_ias = 0.0
local result_crab = 0.0
local result_centerline = 0.0
local result_runway_detected = false
local result_airport_icao = ""
local result_runway_name = ""
local result_runway_heading_deg = 0.0
local result_groundspeed_kt = 0.0
local result_heading_error = 0.0
local result_track_error = 0.0
local result_touchdown_distance_m = 0.0
local result_flare_height_m = 0.0
local result_flare_duration_s = 0.0
local result_flare_vspeed_fpm = 0.0
local result_flare_ias_kt = 0.0
local result_flare_pitch_change_deg = 0.0
local result_flare_descent_reduction_fpm = 0.0
local result_flare_distance_m = 0.0
result_score_flare_distance_m = 0.0
result_score_distance_start_agl_m = 0.0
result_score_distance_start_mode = "FLARE"
result_preflare_detected = false
result_preflare_height_m = 0.0
result_preflare_lead_time_s = 0.0
result_preflare_peak_joystick_percent = 0.0
local result_bounce_count = 0
local result_wind_speed_kt = 0.0
local result_wind_direction_deg = 0.0
local result_max_wind_30s_kt = 0.0
local result_landing_score = 0

-- Armed when a new landing result has been finalized. The analysis windows
-- are opened once when the parking brake is subsequently applied.
post_landing_windows_armed = false
post_landing_parking_brake_latched = false
post_landing_deferred_open_requested = false
post_landing_auto_open_disabled_logged = false
post_landing_auto_open_last_attempt_time = nil
post_landing_auto_open_attempts = 0
POST_LANDING_AUTO_OPEN_RETRY_INTERVAL_S = 0.50
POST_LANDING_PARKING_BRAKE_THRESHOLD = 0.50

-- Real-time acceleration in the aircraft reference frame.
local filtered_axial_g = 0.0
local filtered_side_g = 0.0
local filtered_vertical_g = 1.0
local total_acceleration_g = 1.0

local flight_max_total_g = nil
local flight_max_axial_g = nil
local flight_min_axial_g = nil
local g_extrema_tracking_active = false

----------------------------------------------------------------------

-- Flare Analysis graph state.
flare_graph_recording = false
flare_graph_ready = false
flare_graph_window = nil
flare_graph_window_visible = false
flare_graph_last_sample_time = nil
flare_graph_start_time = nil
flare_graph_previous_ra_ft = nil
flare_graph_time_s = {}
flare_graph_vertical_speed_fpm = {}
flare_graph_filtered_yoke_time_s = {}
flare_graph_filtered_yoke_pitch_percent = {}
flare_graph_pitch_deg = {}
flare_graph_lateral_deviation_m = {}
flare_graph_radio_altitude_ft = {}
flare_graph_touchdown_time_s = nil
flare_graph_runway_exit_time_s = nil
flare_graph_touchdown_recorded = false
flare_graph_exit_candidate_start_time = nil
flare_graph_exit_candidate_onset_index = nil

-- Local atmospheric wind at the aircraft position.
-- These X-Plane aircraft-weather datarefs provide the wind currently acting
-- on the aircraft rather than a manually selected weather-layer value.
dataref(
    "wind_speed_kt",
    "sim/weather/aircraft/wind_speed_kts",
    "readonly"
)
dataref(
    "wind_direction_deg",
    "sim/weather/aircraft/wind_direction_degt",
    "readonly"
)

local result_headwind = 0.0
local result_crosswind = 0.0
local flare_graph_detection_time_s = nil
local flare_graph_detection_ra_ft = nil
flare_graph_detection_max_joystick_percent = nil
flare_graph_detection_threshold_percent = nil
flare_graph_detection_phase_peak_percent = nil
flare_graph_detection_phase_peak_fraction = nil
flare_graph_detection_phase_index = nil
flare_graph_detection_phase_count = nil
flare_graph_detection_onset_mode = nil
preflare_graph_detection_time_s = nil
preflare_graph_detection_ra_ft = nil
preflare_graph_detection_peak_joystick_percent = nil
preflare_graph_detection_peak_fraction = nil
preflare_graph_detection_threshold_percent = nil

-- HELPER FUNCTIONS

----------------------------------------------------------------------

local function clamp(value, minimum, maximum)
    if value < minimum then return minimum end
    if value > maximum then return maximum end
    return value
end

local function round(value)
    if value >= 0 then return math.floor(value + 0.5) end
    return math.ceil(value - 0.5)
end

local function normalize_angle_180(angle)
    while angle > 180.0 do angle = angle - 360.0 end
    while angle < -180.0 do angle = angle + 360.0 end
    return angle
end


local function calculate_wind_components(runway_heading_deg)
    -- X-Plane reports the direction the wind is coming from.
    -- Positive axial component means headwind; negative means tailwind.
    -- Positive lateral component means wind from the right.
    local speed_kt = math.max(0.0, tonumber(wind_speed_kt) or 0.0)
    local direction_deg = (tonumber(wind_direction_deg) or 0.0) % 360.0
    local runway_deg = tonumber(runway_heading_deg) or 0.0

    local relative_angle =
        math.rad(normalize_angle_180(direction_deg - runway_deg))

    local axial_component = speed_kt * math.cos(relative_angle)
    local lateral_component = speed_kt * math.sin(relative_angle)

    return axial_component, lateral_component
end

local function ensure_trailing_separator(path)
    if path == nil or path == "" then
        return ""
    end

    local last_character = string.sub(path, -1)

    if last_character ~= "/" and last_character ~= "\\" then
        return path .. "/"
    end

    return path
end

local function xplane_root_directory()
    if SYSTEM_DIRECTORY ~= nil and SYSTEM_DIRECTORY ~= "" then
        return ensure_trailing_separator(SYSTEM_DIRECTORY)
    end

    local scripts_suffix = "Resources/plugins/FlyWithLua/Scripts/"
    local normalized = string.gsub(SCRIPT_DIRECTORY or "", "\\", "/")
    local suffix_start = string.find(normalized, scripts_suffix, 1, true)

    if suffix_start ~= nil then
        return string.sub(normalized, 1, suffix_start - 1)
    end

    return ""
end

local function split_whitespace(line)
    local values = {}

    for value in string.gmatch(line or "", "%S+") do
        values[#values + 1] = value
    end

    return values
end

local function file_exists(path)
    local file = io.open(path, "r")

    if file == nil then
        return false
    end

    file:close()
    return true
end

local function runway_cache_path()
    return (SCRIPT_DIRECTORY or "") .. RUNWAY_CACHE_FILENAME
end

local function runway_spatial_cell_key(latitude_cell, longitude_cell)
    return tostring(latitude_cell) .. ":" .. tostring(longitude_cell)
end

local function runway_approximate_distance_m(
    latitude_one,
    longitude_one,
    latitude_two,
    longitude_two
)
    local mean_latitude_rad =
        math.rad((latitude_one + latitude_two) * 0.5)
    local north_m = (latitude_two - latitude_one) * 111320.0
    local east_m =
        (longitude_two - longitude_one)
        * 111320.0
        * math.cos(mean_latitude_rad)

    return math.sqrt(east_m * east_m + north_m * north_m)
end

local function build_runway_spatial_index()
    runway_spatial_index = {}
    runway_spatial_cell_count = 0

    for _, runway in ipairs(runway_database) do
        local lat_one = tonumber(runway.lat_one)
        local lon_one = tonumber(runway.lon_one)
        local lat_two = tonumber(runway.lat_two)
        local lon_two = tonumber(runway.lon_two)

        if lat_one ~= nil and lon_one ~= nil
            and lat_two ~= nil and lon_two ~= nil
        then
            runway.mid_lat = (lat_one + lat_two) * 0.5
            runway.mid_lon = (lon_one + lon_two) * 0.5
            runway.half_length_m = runway_approximate_distance_m(
                lat_one,
                lon_one,
                lat_two,
                lon_two
            ) * 0.5

            -- Expand every runway bounding box by the maximum detection
            -- distance. An aircraft within 300 m of the segment is therefore
            -- guaranteed to query a cell containing that runway.
            local latitude_margin_deg =
                RUNWAY_DETECTION_MAX_DISTANCE_M / 111320.0
            local longitude_scale = math.max(
                0.05,
                math.abs(math.cos(math.rad(runway.mid_lat)))
            )
            local longitude_margin_deg = math.min(
                1.0,
                RUNWAY_DETECTION_MAX_DISTANCE_M
                    / (111320.0 * longitude_scale)
            )

            local first_latitude_cell = math.floor(
                (math.min(lat_one, lat_two) - latitude_margin_deg)
                / RUNWAY_SPATIAL_CELL_DEG
            )
            local last_latitude_cell = math.floor(
                (math.max(lat_one, lat_two) + latitude_margin_deg)
                / RUNWAY_SPATIAL_CELL_DEG
            )
            local first_longitude_cell = math.floor(
                (math.min(lon_one, lon_two) - longitude_margin_deg)
                / RUNWAY_SPATIAL_CELL_DEG
            )
            local last_longitude_cell = math.floor(
                (math.max(lon_one, lon_two) + longitude_margin_deg)
                / RUNWAY_SPATIAL_CELL_DEG
            )

            for latitude_cell = first_latitude_cell, last_latitude_cell do
                for longitude_cell =
                    first_longitude_cell,
                    last_longitude_cell
                do
                    local key = runway_spatial_cell_key(
                        latitude_cell,
                        longitude_cell
                    )
                    local bucket = runway_spatial_index[key]

                    if bucket == nil then
                        bucket = {}
                        runway_spatial_index[key] = bucket
                        runway_spatial_cell_count =
                            runway_spatial_cell_count + 1
                    end

                    bucket[#bucket + 1] = runway
                end
            end
        end
    end
end

local function load_runway_cache()
    local cache_file = io.open(runway_cache_path(), "r")

    if cache_file == nil then
        return false
    end

    local expected_header = string.format(
        "# LandingMonitor runway cache v%d",
        RUNWAY_CACHE_FORMAT_VERSION
    )
    local cache_header = cache_file:read("*l")

    if cache_header ~= expected_header then
        cache_file:close()
        logMsg(
            "[Landing Monitor] Legacy runway cache rejected; rebuilding with scenery priority and spatial indexing."
        )
        return false
    end

    runway_database = {}

    for line in cache_file:lines() do
        local airport, runway_one, lat_one, lon_one,
            runway_two, lat_two, lon_two, source_priority, source_path =
            string.match(
                line,
                "^([^|]*)|([^|]*)|([^|]*)|([^|]*)|([^|]*)|([^|]*)|([^|]*)|([^|]*)|(.*)$"
            )

        local numeric_lat_one = tonumber(lat_one)
        local numeric_lon_one = tonumber(lon_one)
        local numeric_lat_two = tonumber(lat_two)
        local numeric_lon_two = tonumber(lon_two)
        local numeric_source_priority = tonumber(source_priority)

        if airport ~= nil and airport ~= ""
            and numeric_lat_one ~= nil and numeric_lon_one ~= nil
            and numeric_lat_two ~= nil and numeric_lon_two ~= nil
            and numeric_source_priority ~= nil
        then
            runway_database[#runway_database + 1] = {
                airport = airport,
                runway_one = runway_one,
                lat_one = numeric_lat_one,
                lon_one = numeric_lon_one,
                runway_two = runway_two,
                lat_two = numeric_lat_two,
                lon_two = numeric_lon_two,
                source_priority = numeric_source_priority,
                source_path = source_path or ""
            }
        end
    end

    cache_file:close()

    if #runway_database > 0 then
        build_runway_spatial_index()
        runway_database_ready = true
        runway_database_status = string.format(
            "%d priority runways from cache | %d spatial cells | max %d exact checks",
            #runway_database,
            runway_spatial_cell_count,
            RUNWAY_EXACT_CANDIDATE_LIMIT
        )
        return true
    end

    return false
end

local function save_runway_cache()
    local cache_file = io.open(runway_cache_path(), "w")

    if cache_file == nil then
        logMsg("[Landing Monitor] Unable to write the runway cache.")
        return
    end

    cache_file:write(string.format(
        "# LandingMonitor runway cache v%d\n",
        RUNWAY_CACHE_FORMAT_VERSION
    ))

    for _, runway in ipairs(runway_database) do
        local safe_source_path = string.gsub(
            tostring(runway.source_path or ""),
            "[|\r\n]",
            " "
        )

        cache_file:write(string.format(
            "%s|%s|%.8f|%.8f|%s|%.8f|%.8f|%d|%s\n",
            runway.airport or "",
            runway.runway_one or "",
            runway.lat_one or 0.0,
            runway.lon_one or 0.0,
            runway.runway_two or "",
            runway.lat_two or 0.0,
            runway.lon_two or 0.0,
            tonumber(runway.source_priority) or 0,
            safe_source_path
        ))
    end

    cache_file:close()
end

local function add_apt_dat_path(paths, seen_paths, path)
    local normalized = string.gsub(path or "", "\\", "/")

    if normalized ~= ""
        and not seen_paths[normalized]
        and file_exists(normalized)
    then
        paths[#paths + 1] = {
            path = normalized,
            priority = #paths + 1
        }
        seen_paths[normalized] = true
    end
end

local function discover_apt_dat_paths()
    local root = xplane_root_directory()
    local paths = {}
    local seen_paths = {}
    local scenery_packs_path = root .. "Custom Scenery/scenery_packs.ini"
    local scenery_packs_file = io.open(scenery_packs_path, "r")

    if scenery_packs_file ~= nil then
        for line in scenery_packs_file:lines() do
            -- Match enabled packs only. SCENERY_PACK_DISABLED deliberately
            -- does not match because SCENERY_PACK must be followed by space.
            local pack_path = string.match(
                line,
                "^%s*SCENERY_PACK%s+(.+)%s*$"
            )

            if pack_path ~= nil then
                pack_path = string.gsub(pack_path, '^"(.*)"$', "%1")

                if pack_path == "*GLOBAL_AIRPORTS*" then
                    add_apt_dat_path(
                        paths,
                        seen_paths,
                        root .. "Global Scenery/Global Airports/Earth nav data/apt.dat"
                    )
                else
                    add_apt_dat_path(
                        paths,
                        seen_paths,
                        ensure_trailing_separator(root .. pack_path)
                            .. "Earth nav data/apt.dat"
                    )
                end
            end
        end

        scenery_packs_file:close()
    end

    -- Fallbacks are appended only when scenery_packs.ini did not already add
    -- the same source. Their lower priority cannot replace a custom airport.
    add_apt_dat_path(
        paths,
        seen_paths,
        root .. "Global Scenery/Global Airports/Earth nav data/apt.dat"
    )
    add_apt_dat_path(
        paths,
        seen_paths,
        root .. "Resources/default scenery/default apt dat/Earth nav data/apt.dat"
    )

    return paths
end

local function commit_priority_airport_runways(
    airport,
    airport_runways,
    source_path,
    source_priority,
    claimed_airports
)
    if airport == ""
        or #airport_runways == 0
        or claimed_airports[airport] ~= nil
    then
        return 0, 0
    end

    claimed_airports[airport] = {
        source_path = source_path,
        source_priority = source_priority
    }

    for _, runway in ipairs(airport_runways) do
        runway.source_path = source_path
        runway.source_priority = source_priority
        runway_database[#runway_database + 1] = runway
    end

    return 1, #airport_runways
end

local function parse_apt_dat_file(
    path,
    source_priority,
    claimed_airports
)
    local apt_file = io.open(path, "r")

    if apt_file == nil then
        return 0, 0
    end

    local current_airport = ""
    local current_airport_runways = {}
    local accepted_airports = 0
    local accepted_runways = 0

    local function commit_current_airport()
        local airport_count, runway_count =
            commit_priority_airport_runways(
                current_airport,
                current_airport_runways,
                path,
                source_priority,
                claimed_airports
            )

        accepted_airports = accepted_airports + airport_count
        accepted_runways = accepted_runways + runway_count
        current_airport_runways = {}
    end

    for line in apt_file:lines() do
        local values = split_whitespace(line)
        local row_code = values[1]

        if row_code == "1" or row_code == "16" or row_code == "17" then
            commit_current_airport()
            current_airport = values[5] or ""
        elseif row_code == "100" and current_airport ~= "" then
            local lat_one = tonumber(values[10])
            local lon_one = tonumber(values[11])
            local lat_two = tonumber(values[19])
            local lon_two = tonumber(values[20])

            if lat_one ~= nil and lon_one ~= nil
                and lat_two ~= nil and lon_two ~= nil
            then
                current_airport_runways[#current_airport_runways + 1] = {
                    airport = current_airport,
                    runway_one = values[9] or "",
                    lat_one = lat_one,
                    lon_one = lon_one,
                    runway_two = values[18] or "",
                    lat_two = lat_two,
                    lon_two = lon_two
                }
            end
        end
    end

    commit_current_airport()
    apt_file:close()
    return accepted_airports, accepted_runways
end

function rebuild_runway_database()
    runway_database = {}
    runway_spatial_index = {}
    runway_spatial_cell_count = 0
    runway_database_ready = false
    runway_database_status = "Building priority runway database"

    local sources = discover_apt_dat_paths()
    local claimed_airports = {}
    local accepted_airports = 0
    local contributing_sources = 0

    for _, source in ipairs(sources) do
        local airport_count, runway_count = parse_apt_dat_file(
            source.path,
            source.priority,
            claimed_airports
        )

        accepted_airports = accepted_airports + airport_count

        if runway_count > 0 then
            contributing_sources = contributing_sources + 1
        end
    end

    if #runway_database > 0 then
        build_runway_spatial_index()
        runway_database_ready = true
        runway_database_status = string.format(
            "%d runways / %d airports / %d priority sources | %d spatial cells | max %d exact checks",
            #runway_database,
            accepted_airports,
            contributing_sources,
            runway_spatial_cell_count,
            RUNWAY_EXACT_CANDIDATE_LIMIT
        )
        save_runway_cache()

        logMsg(
            "[Landing Monitor] Runway database rebuilt: "
            .. runway_database_status
        )
    else
        runway_database_status = "No apt.dat runway data found"
        logMsg("[Landing Monitor] " .. runway_database_status)
    end
end

function initialize_runway_database()
    if not load_runway_cache() then
        rebuild_runway_database()
    else
        logMsg("[Landing Monitor] " .. runway_database_status)
    end
end

local function local_offset_m(reference_lat, reference_lon, latitude, longitude)
    local mean_latitude_rad = math.rad((reference_lat + latitude) * 0.5)

    local north_m = (latitude - reference_lat) * 111320.0
    local east_m =
        (longitude - reference_lon)
        * 111320.0
        * math.cos(mean_latitude_rad)

    return east_m, north_m
end


local function distance_between_coordinates_m(lat_one, lon_one, lat_two, lon_two)
    local east_m, north_m =
        local_offset_m(lat_one, lon_one, lat_two, lon_two)

    return math.sqrt(east_m * east_m + north_m * north_m)
end

local function calculate_touchdown_distance_from_threshold_m(runway)
    if runway == nil then
        return 0.0
    end

    local aircraft_east, aircraft_north =
        local_offset_m(
            runway.reference_lat,
            runway.reference_lon,
            lr_latitude,
            lr_longitude
        )

    local heading_rad = math.rad(runway.heading)
    local forward_east = math.sin(heading_rad)
    local forward_north = math.cos(heading_rad)

    return math.max(
        0.0,
        aircraft_east * forward_east + aircraft_north * forward_north
    )
end

local function update_wind_history(now)
    wind_history[#wind_history + 1] = {
        time = now,
        speed = math.max(0.0, tonumber(wind_speed_kt) or 0.0)
    }

    while #wind_history > 0
        and (now - wind_history[1].time) > WIND_HISTORY_SECONDS
    do
        table.remove(wind_history, 1)
    end

    max_wind_speed_30s = 0.0

    for _, sample in ipairs(wind_history) do
        if sample.speed > max_wind_speed_30s then
            max_wind_speed_30s = sample.speed
        end
    end
end

function clear_flare_graph_capture()
    flare_graph_recording = false
    flare_graph_ready = false
    flare_graph_last_sample_time = nil
    flare_graph_start_time = nil
    flare_graph_time_s = {}
    flare_graph_vertical_speed_fpm = {}
        flare_graph_filtered_yoke_time_s = {}
    flare_graph_filtered_yoke_pitch_percent = {}
    flare_graph_pitch_deg = {}
    flare_graph_lateral_deviation_m = {}
    flare_graph_radio_altitude_ft = {}
    flare_graph_touchdown_time_s = nil
    flare_graph_runway_exit_time_s = nil
    flare_graph_touchdown_recorded = false
    flare_graph_exit_candidate_start_time = nil
    flare_graph_exit_candidate_onset_index = nil

    -- Marker data belongs to one approach only. Resetting it here prevents
    -- a previous landing's FLARE marker from appearing in the next graph.
    flare_graph_detection_time_s = nil
    flare_graph_detection_ra_ft = nil
    flare_graph_detection_max_joystick_percent = nil
    flare_graph_detection_threshold_percent = nil
    flare_graph_detection_phase_peak_percent = nil
    flare_graph_detection_phase_peak_fraction = nil
    flare_graph_detection_phase_index = nil
    flare_graph_detection_phase_count = nil
    flare_graph_detection_onset_mode = nil
    preflare_graph_detection_time_s = nil
    preflare_graph_detection_ra_ft = nil
    preflare_graph_detection_peak_joystick_percent = nil
    preflare_graph_detection_peak_fraction = nil
    preflare_graph_detection_threshold_percent = nil
end

function flare_graph_current_lateral_deviation_m()
    -- This calculation is intentionally performed here instead of calling
    -- calculate_centerline_offset_m(). That helper is declared later in the
    -- script as a local function and is therefore not visible from this
    -- earlier function definition in Lua 5.1.
    if detected_runway == nil then
        return 0.0
    end

    local reference_lat = tonumber(detected_runway.reference_lat)
    local reference_lon = tonumber(detected_runway.reference_lon)
    local runway_heading = tonumber(detected_runway.heading)
    local aircraft_lat = tonumber(lr_latitude)
    local aircraft_lon = tonumber(lr_longitude)

    if reference_lat == nil
        or reference_lon == nil
        or runway_heading == nil
        or aircraft_lat == nil
        or aircraft_lon == nil
    then
        return 0.0
    end

    local aircraft_east, aircraft_north =
        local_offset_m(
            reference_lat,
            reference_lon,
            aircraft_lat,
            aircraft_lon
        )

    local runway_rad = math.rad(runway_heading)

    -- Positive values are to the right of the runway centerline in the
    -- selected landing direction; negative values are to the left.
    local right_east = math.cos(runway_rad)
    local right_north = -math.sin(runway_rad)

    return
        aircraft_east * right_east
        + aircraft_north * right_north
end

function append_flare_graph_sample(now)
    -- All graph arrays must always have exactly the same number of elements.
    -- Refuse additional samples when the configured memory limit is reached.
    if #flare_graph_time_s >= FLARE_GRAPH_MAX_SAMPLES then
        return false
    end

    local elapsed = math.max(0.0, now - (flare_graph_start_time or now))
    flare_graph_time_s[#flare_graph_time_s + 1] = elapsed
    flare_graph_vertical_speed_fpm[#flare_graph_vertical_speed_fpm + 1] =
        (tonumber(lr_local_vy) or 0.0) * MPS_TO_FPM
    flare_graph_pitch_deg[#flare_graph_pitch_deg + 1] =
        tonumber(lr_pitch) or 0.0
    -- The landing runway is selected at touchdown. Before touchdown, or if
    -- no runway can be detected, lateral deviation is stored as zero because
    -- no reliable runway-centerline reference is available yet.
    flare_graph_lateral_deviation_m[#flare_graph_lateral_deviation_m + 1] =
        flare_graph_touchdown_recorded
            and flare_graph_current_lateral_deviation_m()
            or 0.0
    flare_graph_radio_altitude_ft[#flare_graph_radio_altitude_ft + 1] =
        math.max(0.0, tonumber(lr_radio_altitude_ft) or 0.0)
    flare_graph_last_sample_time = now
    return true
end

function start_flare_graph_capture(now)
    clear_flare_graph_capture()
    flare_graph_recording = true
    flare_graph_start_time = now
    append_flare_graph_sample(now)
    logMsg("[Landing Monitor] Flare and rollout recording started at 50 ft RA.")
end

function mark_flare_graph_touchdown(now)
    if not flare_graph_recording or flare_graph_touchdown_recorded then
        return
    end

    flare_graph_touchdown_recorded = true
    flare_graph_touchdown_time_s =
        math.max(0.0, now - (flare_graph_start_time or now))

    -- Add a touchdown sample immediately, now that the runway has been
    -- identified and a valid centerline offset can be calculated.
    append_flare_graph_sample(now)

    -- The detector signal is produced from the airborne history. Extend only
    -- its displayed endpoint to the exact touchdown time, using the final
    -- filtered airborne value. This keeps the curve and TOUCHDOWN marker on
    -- the same time axis without introducing post-touchdown control input.
    if #flare_graph_filtered_yoke_pitch_percent > 0 then
        local last_filtered_time =
            tonumber(flare_graph_filtered_yoke_time_s[#flare_graph_filtered_yoke_time_s])
            or 0.0

        if flare_graph_touchdown_time_s > last_filtered_time then
            flare_graph_filtered_yoke_time_s[#flare_graph_filtered_yoke_time_s + 1] =
                flare_graph_touchdown_time_s
            flare_graph_filtered_yoke_pitch_percent[#flare_graph_filtered_yoke_pitch_percent + 1] =
                flare_graph_filtered_yoke_pitch_percent[#flare_graph_filtered_yoke_pitch_percent]
        end
    end
end

function trim_flare_graph_to_index(last_index)
    local keep = math.max(1, math.min(last_index, #flare_graph_time_s))
    local arrays = {
        flare_graph_time_s,
        flare_graph_vertical_speed_fpm,
        flare_graph_pitch_deg,
        flare_graph_lateral_deviation_m,
        flare_graph_radio_altitude_ft
    }

    for _, values in ipairs(arrays) do
        while #values > keep do
            table.remove(values)
        end
    end
end

function finish_flare_graph_capture(reason)
    if not flare_graph_recording then
        return
    end

    flare_graph_recording = false
    flare_graph_ready = (#flare_graph_time_s > 1)

    if flare_graph_ready then
        logMsg(string.format(
            "[Landing Monitor] Flare and rollout analysis ready: %d samples (%s).",
            #flare_graph_time_s,
            reason or "recording completed"
        ))
    end
end

function update_rollout_exit_detection(now)
    -- Detect a deliberate runway-exit turn from the growth of the absolute
    -- centerline deviation. Both left and right exits are treated identically.
    --
    -- The detector intentionally uses absolute deviation for the exit decision,
    -- while the graph retains the signed value (+right / -left).
    local sample_count = #flare_graph_lateral_deviation_m
    if not flare_graph_touchdown_recorded
        or detected_runway == nil
        or sample_count < 3
    then
        return false
    end

    local current_offset =
        math.abs(flare_graph_lateral_deviation_m[sample_count] or 0.0)
    local previous_offset =
        math.abs(flare_graph_lateral_deviation_m[sample_count - 1] or 0.0)
    local current_time = flare_graph_time_s[sample_count] or 0.0
    local previous_sample_time = flare_graph_time_s[sample_count - 1] or current_time
    local dt = math.max(0.001, current_time - previous_sample_time)
    local outward_rate_mps = (current_offset - previous_offset) / dt

    local exit_turn =
        current_offset >= ROLLOUT_EXIT_MIN_OFFSET_M
        and outward_rate_mps >= ROLLOUT_EXIT_MIN_RATE_MPS

    if exit_turn then
        if flare_graph_exit_candidate_start_time == nil then
            flare_graph_exit_candidate_start_time = now
            local margin_samples = math.floor(
                ROLLOUT_EXIT_TRIM_MARGIN_S
                / FLARE_GRAPH_SAMPLE_INTERVAL_S
                + 0.5
            )
            flare_graph_exit_candidate_onset_index =
                math.max(1, sample_count - margin_samples)
        elseif (now - flare_graph_exit_candidate_start_time)
            >= ROLLOUT_EXIT_CONFIRM_TIME_S
        then
            local trim_index =
                flare_graph_exit_candidate_onset_index or sample_count

            trim_flare_graph_to_index(trim_index)
            flare_graph_runway_exit_time_s =
                flare_graph_time_s[#flare_graph_time_s] or current_time
            finish_flare_graph_capture("rapid runway exit detected")
            return true
        end
    else
        flare_graph_exit_candidate_start_time = nil
        flare_graph_exit_candidate_onset_index = nil
    end

    return false
end

function update_flare_graph_capture(now, on_ground)
    local ra_ft = math.max(0.0, tonumber(lr_radio_altitude_ft) or 0.0)
    local descending = (tonumber(lr_local_vy) or 0.0) < 0.0

    -- Arm a fresh capture only after the aircraft has climbed above the reset height.
    if not on_ground and ra_ft > FLARE_GRAPH_RESET_RA_FT and not landing_active then
        if not flare_graph_recording then
            flare_graph_ready = false
            flare_graph_previous_ra_ft = ra_ft
        end
    end

    if not flare_graph_recording
        and not on_ground
        and armed
        and descending
        and ra_ft > 0.0
        and ra_ft <= FLARE_GRAPH_START_RA_FT
        and (flare_graph_previous_ra_ft == nil
            or flare_graph_previous_ra_ft > FLARE_GRAPH_START_RA_FT)
    then
        start_flare_graph_capture(now)
    end

    if flare_graph_recording
        and (flare_graph_last_sample_time == nil
            or (now - flare_graph_last_sample_time) >= FLARE_GRAPH_SAMPLE_INTERVAL_S)
    then
        local sample_added = append_flare_graph_sample(now)

        -- A full buffer represents 120 seconds at 20 Hz with the default
        -- configuration. Stop cleanly instead of leaving the recorder active.
        if not sample_added then
            finish_flare_graph_capture("maximum sample capacity reached")
            flare_graph_previous_ra_ft = ra_ft
            return
        end

        if flare_graph_touchdown_recorded then
            if update_rollout_exit_detection(now) then
                flare_graph_previous_ra_ft = ra_ft
                return
            end

            local groundspeed_kt =
                math.max(0.0, tonumber(lr_groundspeed_mps) or 0.0)
                * MPS_TO_KT

            if groundspeed_kt <= ROLLOUT_GRAPH_STOP_GROUNDSPEED_KT then
                finish_flare_graph_capture("groundspeed reached 30 kt")
            end
        end
    end

    flare_graph_previous_ra_ft = ra_ft
end

local function reset_flare_tracking()
    flare_active = false
    flare_start_time = nil
    flare_start_agl_m = 0.0
    flare_start_vspeed_fpm = 0.0
    flare_start_ias_kt = 0.0
    flare_start_pitch_deg = 0.0
    flare_distance_m = 0.0
    flare_score_distance_m = 0.0
    score_distance_start_agl_m = 0.0
    score_distance_start_mode = "FLARE"
    flare_detection_history = {}

    preflare_active = false
    preflare_start_time = nil
    preflare_start_agl_m = 0.0
    preflare_peak_joystick_percent = 0.0
    preflare_peak_fraction_of_maximum = 0.0
    preflare_distance_m = 0.0
end

function flare_simple_sorted_copy(values)
    local sorted = {}

    for index = 1, #values do
        sorted[index] = tonumber(values[index]) or 0.0
    end

    table.sort(sorted)
    return sorted
end

function flare_simple_median(values)
    if #values == 0 then
        return 0.0
    end

    local sorted = flare_simple_sorted_copy(values)
    local middle = math.floor(#sorted * 0.5)

    if (#sorted % 2) == 1 then
        return sorted[middle + 1]
    end

    return (sorted[middle] + sorted[middle + 1]) * 0.5
end

function flare_simple_median_three(values, index)
    local neighbourhood = {}
    local first_index = math.max(1, index - 1)
    local last_index = math.min(#values, index + 1)

    for sample_index = first_index, last_index do
        neighbourhood[#neighbourhood + 1] =
            tonumber(values[sample_index]) or 0.0
    end

    return flare_simple_median(neighbourhood)
end

function flare_simple_build_filtered_signal(history)
    ------------------------------------------------------------------
    -- FILTERED JOYSTICK POSITION AND DERIVATIVE
    --
    -- 1. A three-sample median removes isolated controller spikes.
    -- 2. A centered weighted local linear regression provides the filtered
    --    position and its derivative at every recorded sample.
    --
    -- Analysis occurs after touchdown, so the centered filter adds no
    -- operational detection delay. It only stabilizes derivative-zero timing.
    ------------------------------------------------------------------
    local times = {}
    local raw_percent = {}
    local median_percent = {}
    local filtered_percent = {}
    local derivative_percent_per_second = {}

    for index = 1, #history do
        times[index] = tonumber(history[index].time) or 0.0
        raw_percent[index] =
            (tonumber(history[index].yoke_pitch) or 0.0) * 100.0
    end

    for index = 1, #raw_percent do
        median_percent[index] =
            flare_simple_median_three(raw_percent, index)
    end

    for index = 1, #history do
        local center_time = times[index]
        local sum_weight = 0.0
        local sum_x = 0.0
        local sum_y = 0.0
        local sum_xx = 0.0
        local sum_xy = 0.0
        local point_count = 0

        for neighbour = 1, #history do
            local relative_time = times[neighbour] - center_time
            local absolute_time = math.abs(relative_time)

            if absolute_time < FLARE_FILTER_HALF_WINDOW_S then
                local weight =
                    1.0 - absolute_time / FLARE_FILTER_HALF_WINDOW_S
                local value = median_percent[neighbour]

                sum_weight = sum_weight + weight
                sum_x = sum_x + weight * relative_time
                sum_y = sum_y + weight * value
                sum_xx = sum_xx + weight * relative_time * relative_time
                sum_xy = sum_xy + weight * relative_time * value
                point_count = point_count + 1
            end
        end

        local denominator =
            sum_weight * sum_xx - sum_x * sum_x

        if point_count >= 3
            and sum_weight > 0.0
            and math.abs(denominator) > 0.000000000001
        then
            local slope =
                (sum_weight * sum_xy - sum_x * sum_y)
                / denominator
            local intercept =
                (sum_y - slope * sum_x) / sum_weight

            filtered_percent[index] = intercept
            derivative_percent_per_second[index] = slope
        else
            filtered_percent[index] = median_percent[index]

            local previous_index = math.max(1, index - 1)
            local next_index = math.min(#history, index + 1)
            local dt = math.max(
                0.000001,
                times[next_index] - times[previous_index]
            )

            derivative_percent_per_second[index] =
                (median_percent[next_index]
                    - median_percent[previous_index])
                / dt
        end
    end

    return times, filtered_percent, derivative_percent_per_second
end

function flare_simple_interpolated_start_sample(
    history,
    previous_index,
    next_index,
    fraction
)
    local previous_sample = history[previous_index]
    local next_sample = history[next_index]
    local ratio = clamp(tonumber(fraction) or 0.0, 0.0, 1.0)

    local function interpolate(field)
        local previous_value =
            tonumber(previous_sample[field]) or 0.0
        local next_value =
            tonumber(next_sample[field]) or previous_value

        return previous_value
            + ratio * (next_value - previous_value)
    end

    return {
        time = interpolate("time"),
        pitch = interpolate("pitch"),
        yoke_pitch = interpolate("yoke_pitch"),
        latitude = interpolate("latitude"),
        longitude = interpolate("longitude"),
        agl = interpolate("agl"),
        vspeed_fpm = interpolate("vspeed_fpm"),
        ias = interpolate("ias")
    }
end

function flare_simple_build_ascending_phases(
    times,
    filtered_values,
    derivatives
)
    ------------------------------------------------------------------
    -- ASCENDING PHASES
    --
    -- One phase begins when the filtered derivative crosses from non-positive
    -- to positive. It ends only after the derivative has remained non-positive
    -- for the short confirmation interval. This merges a one-sample plateau
    -- without reintroducing the former macro-movement logic.
    ------------------------------------------------------------------
    local phases = {}
    local history_count = #times
    local index = 2

    while index <= history_count do
        local previous_derivative =
            tonumber(derivatives[index - 1]) or 0.0
        local current_derivative =
            tonumber(derivatives[index]) or 0.0

        if previous_derivative <= 0.0 and current_derivative > 0.0 then
            local previous_index = index - 1
            local derivative_difference =
                current_derivative - previous_derivative
            local zero_fraction = 0.5

            if math.abs(derivative_difference) > 0.000000000001 then
                zero_fraction = clamp(
                    -previous_derivative / derivative_difference,
                    0.0,
                    1.0
                )
            end

            local zero_time =
                times[previous_index]
                + zero_fraction
                * (times[index] - times[previous_index])
            local zero_value =
                filtered_values[previous_index]
                + zero_fraction
                * (filtered_values[index]
                    - filtered_values[previous_index])

            local phase_end_index = history_count
            local non_positive_start_index = nil
            local scan_index = index

            while scan_index <= history_count do
                if (tonumber(derivatives[scan_index]) or 0.0) > 0.0 then
                    non_positive_start_index = nil
                else
                    if non_positive_start_index == nil then
                        non_positive_start_index = scan_index
                    end

                    local non_positive_duration =
                        times[scan_index]
                        - times[non_positive_start_index]

                    if non_positive_duration
                        >= FLARE_ASCENT_END_CONFIRM_S
                    then
                        phase_end_index = math.max(
                            index,
                            non_positive_start_index - 1
                        )
                        break
                    end
                end

                scan_index = scan_index + 1
            end

            local peak_index = index
            local peak_value = filtered_values[index]

            for sample_index = index, phase_end_index do
                if filtered_values[sample_index] > peak_value then
                    peak_value = filtered_values[sample_index]
                    peak_index = sample_index
                end
            end

            local technical_sample_count =
                peak_index - previous_index + 1

            if technical_sample_count >= FLARE_MIN_TECHNICAL_SAMPLES
                and peak_value > zero_value
            then
                phases[#phases + 1] = {
                    previous_index = previous_index,
                    crossing_index = index,
                    zero_fraction = zero_fraction,
                    zero_time = zero_time,
                    zero_value = zero_value,
                    peak_index = peak_index,
                    peak_value = peak_value,
                    end_index = phase_end_index,
                    sample_count = technical_sample_count
                }
            end

            index = math.max(index + 1, phase_end_index + 1)
        else
            index = index + 1
        end
    end

    return phases
end

function flare_simple_refine_effective_onset(times, derivatives, phase)
    ------------------------------------------------------------------
    -- EFFECTIVE FLARE ONSET INSIDE THE SELECTED PHASE
    --
    -- The phase itself has already qualified by reaching the configured
    -- fraction of the approach maximum. This pass changes timing only:
    --
    -- 1. Find the maximum positive derivative inside the selected phase.
    -- 2. Find the first interval remaining at or above 25 percent of that
    --    maximum for 0.15 s.
    -- 3. Prefer the latest derivative zero no more than 0.40 s before that
    --    interval. If none exists, use the interpolated slope-threshold
    --    crossing itself.
    --
    -- The threshold is relative to the selected phase and therefore remains
    -- independent of absolute joystick sensitivity and aircraft type.
    ------------------------------------------------------------------
    local phase_start_index = phase.crossing_index
    local phase_peak_index = phase.peak_index
    local maximum_positive_slope = 0.0

    for sample_index = phase_start_index, phase_peak_index do
        maximum_positive_slope = math.max(
            maximum_positive_slope,
            tonumber(derivatives[sample_index]) or 0.0
        )
    end

    if maximum_positive_slope <= 0.0 then
        return
            phase.previous_index,
            phase.crossing_index,
            phase.zero_fraction,
            "phase zero fallback"
    end

    local slope_threshold =
        maximum_positive_slope * FLARE_EFFECTIVE_SLOPE_FRACTION
    local significant_slope_index = nil

    for sample_index = phase_start_index, phase_peak_index do
        if (tonumber(derivatives[sample_index]) or 0.0)
            >= slope_threshold
        then
            local confirmation_index = sample_index
            local confirmation_reached = false

            while confirmation_index <= phase_peak_index do
                if (tonumber(derivatives[confirmation_index]) or 0.0)
                    < slope_threshold
                then
                    break
                end

                if (times[confirmation_index] - times[sample_index])
                    + 0.000001 >= FLARE_EFFECTIVE_SLOPE_CONFIRM_S
                then
                    confirmation_reached = true
                    break
                end

                confirmation_index = confirmation_index + 1
            end

            if confirmation_reached then
                significant_slope_index = sample_index
                break
            end
        end
    end

    if significant_slope_index == nil then
        return
            phase.previous_index,
            phase.crossing_index,
            phase.zero_fraction,
            "phase zero fallback"
    end

    local selected_zero_previous_index = nil
    local selected_zero_crossing_index = nil
    local selected_zero_fraction = nil

    for crossing_index = phase.crossing_index, significant_slope_index do
        local previous_index = crossing_index - 1

        if previous_index >= 1
            and (tonumber(derivatives[previous_index]) or 0.0) <= 0.0
            and (tonumber(derivatives[crossing_index]) or 0.0) > 0.0
        then
            local previous_derivative =
                tonumber(derivatives[previous_index]) or 0.0
            local crossing_derivative =
                tonumber(derivatives[crossing_index]) or 0.0
            local derivative_difference =
                crossing_derivative - previous_derivative
            local zero_fraction = 0.5

            if math.abs(derivative_difference) > 0.000000000001 then
                zero_fraction = clamp(
                    -previous_derivative / derivative_difference,
                    0.0,
                    1.0
                )
            end

            local zero_time =
                times[previous_index]
                + zero_fraction
                * (times[crossing_index] - times[previous_index])

            if (times[significant_slope_index] - zero_time)
                <= FLARE_EFFECTIVE_ZERO_LOOKBACK_S
            then
                selected_zero_previous_index = previous_index
                selected_zero_crossing_index = crossing_index
                selected_zero_fraction = zero_fraction
            end
        end
    end

    if selected_zero_previous_index ~= nil then
        return
            selected_zero_previous_index,
            selected_zero_crossing_index,
            selected_zero_fraction,
            "nearby derivative zero"
    end

    local previous_index = math.max(1, significant_slope_index - 1)
    local previous_derivative =
        tonumber(derivatives[previous_index]) or 0.0
    local current_derivative =
        tonumber(derivatives[significant_slope_index]) or previous_derivative
    local derivative_difference = current_derivative - previous_derivative
    local crossing_fraction = 1.0

    if math.abs(derivative_difference) > 0.000000000001 then
        crossing_fraction = clamp(
            (slope_threshold - previous_derivative)
            / derivative_difference,
            0.0,
            1.0
        )
    end

    return
        previous_index,
        significant_slope_index,
        crossing_fraction,
        "significant slope"
end

function flare_simple_distance_from_start_to_touchdown(
    history,
    start_sample,
    crossing_index
)
    -- Reconstruct travelled path distance from an interpolated derivative-zero
    -- sample to touchdown, including the partial first segment.
    local distance_m = 0.0
    local previous_latitude = start_sample.latitude
    local previous_longitude = start_sample.longitude

    for history_index = crossing_index, #history do
        local history_sample = history[history_index]

        distance_m = distance_m
            + distance_between_coordinates_m(
                previous_latitude,
                previous_longitude,
                history_sample.latitude,
                history_sample.longitude
            )

        previous_latitude = history_sample.latitude
        previous_longitude = history_sample.longitude
    end

    return distance_m
end

local function detect_flare_from_complete_approach_history()
    ------------------------------------------------------------------
    -- PRIMARY POST-TOUCHDOWN FLARE DETECTION
    --
    -- 1. Filter the full pre-touchdown joystick curve.
    -- 2. Find every derivative zero followed by an ascending phase.
    -- 3. Calculate the positive maximum deflection for this landing.
    -- 4. FLARE phase = first phase reaching 80% of that maximum.
    -- 5. Refine its effective onset with a sustained relative-slope gate.
    -- 6. PRE-FLARE = last earlier phase reaching 50% of that maximum.
    -- 7. Score distance starts midway between PRE-FLARE and FLARE when both exist.
    ------------------------------------------------------------------
    if flare_active
        or #flare_detection_history
            < FLARE_MIN_TECHNICAL_SAMPLES * 2
    then
        return false
    end

    local history_count = #flare_detection_history
    local times, filtered_values, derivatives =
        flare_simple_build_filtered_signal(flare_detection_history)

    -- Preserve the exact filtered detector trace for the graph. Times are
    -- converted to the same 50-ft-capture reference used by all graph markers.
    flare_graph_filtered_yoke_time_s = {}
    flare_graph_filtered_yoke_pitch_percent = {}

    if flare_graph_start_time ~= nil then
        for sample_index = 1, history_count do
            flare_graph_filtered_yoke_time_s[sample_index] = math.max(
                0.0,
                times[sample_index] - flare_graph_start_time
            )
            flare_graph_filtered_yoke_pitch_percent[sample_index] =
                filtered_values[sample_index]
        end
    end

    local maximum_joystick_percent = 0.0

    for sample_index = 1, history_count do
        maximum_joystick_percent = math.max(
            maximum_joystick_percent,
            tonumber(filtered_values[sample_index]) or 0.0
        )
    end

    local flare_threshold_percent =
        maximum_joystick_percent * FLARE_MAIN_PEAK_FRACTION
    local preflare_threshold_percent =
        maximum_joystick_percent * PREFLARE_PEAK_FRACTION
    local ascending_phases = flare_simple_build_ascending_phases(
        times,
        filtered_values,
        derivatives
    )

    flare_graph_detection_max_joystick_percent =
        maximum_joystick_percent
    flare_graph_detection_threshold_percent =
        flare_threshold_percent
    flare_graph_detection_phase_count = #ascending_phases
    preflare_graph_detection_threshold_percent =
        preflare_threshold_percent

    if maximum_joystick_percent <= 0.0 then
        logMsg(
            "[Landing Monitor] Flare not detected: no positive filtered joystick deflection before touchdown."
        )
        return false
    end

    local selected_flare = nil
    local selected_flare_index = nil

    for phase_index = 1, #ascending_phases do
        local phase = ascending_phases[phase_index]

        if phase.peak_value > flare_threshold_percent then
            selected_flare = phase
            selected_flare_index = phase_index
            break
        end
    end

    if selected_flare == nil then
        logMsg(string.format(
            "[Landing Monitor] Flare not detected: %d ascending phase(s), maximum joystick %.2f%%, required phase peak %.2f%% (%.0f%% of maximum).",
            #ascending_phases,
            maximum_joystick_percent,
            flare_threshold_percent,
            FLARE_MAIN_PEAK_FRACTION * 100.0
        ))
        return false
    end

    local selected_preflare = nil

    for phase_index = 1, selected_flare_index - 1 do
        local phase = ascending_phases[phase_index]

        if phase.peak_value > preflare_threshold_percent then
            selected_preflare = phase
        end
    end

    local flare_start_previous_index,
        flare_start_crossing_index,
        flare_start_fraction,
        flare_onset_mode = flare_simple_refine_effective_onset(
            times,
            derivatives,
            selected_flare
        )

    local start_sample = flare_simple_interpolated_start_sample(
        flare_detection_history,
        flare_start_previous_index,
        flare_start_crossing_index,
        flare_start_fraction
    )

    flare_active = true
    flare_start_time = start_sample.time
    flare_start_agl_m = start_sample.agl
    flare_start_vspeed_fpm = start_sample.vspeed_fpm
    flare_start_ias_kt = start_sample.ias
    flare_start_pitch_deg = start_sample.pitch

    flare_distance_m = flare_simple_distance_from_start_to_touchdown(
        flare_detection_history,
        start_sample,
        flare_start_crossing_index
    )

    -- Default scoring behavior when no PRE-FLARE is available.
    flare_score_distance_m = flare_distance_m
    score_distance_start_agl_m = start_sample.agl
    score_distance_start_mode = "FLARE"

    flare_graph_detection_phase_peak_percent =
        selected_flare.peak_value
    flare_graph_detection_phase_peak_fraction =
        selected_flare.peak_value
        / math.max(0.000001, maximum_joystick_percent)
    flare_graph_detection_phase_index = selected_flare_index
    flare_graph_detection_onset_mode = flare_onset_mode

    if flare_graph_start_time ~= nil then
        flare_graph_detection_time_s = math.max(
            0.0,
            start_sample.time - flare_graph_start_time
        )
        flare_graph_detection_ra_ft = start_sample.agl * M_TO_FT
    end

    if selected_preflare ~= nil then
        local preflare_sample = flare_simple_interpolated_start_sample(
            flare_detection_history,
            selected_preflare.previous_index,
            selected_preflare.crossing_index,
            selected_preflare.zero_fraction
        )

        preflare_active = true
        preflare_start_time = preflare_sample.time
        preflare_start_agl_m = preflare_sample.agl
        preflare_peak_joystick_percent = selected_preflare.peak_value
        preflare_peak_fraction_of_maximum =
            selected_preflare.peak_value
            / math.max(0.000001, maximum_joystick_percent)
        preflare_distance_m = flare_simple_distance_from_start_to_touchdown(
            flare_detection_history,
            preflare_sample,
            selected_preflare.crossing_index
        )

        -- Use the midpoint of the flown PRE-FLARE-to-FLARE path segment as the
        -- start of the distance component used by the Landing Score.
        flare_score_distance_m =
            (preflare_distance_m + flare_distance_m) * 0.5
        score_distance_start_agl_m =
            (preflare_sample.agl + start_sample.agl) * 0.5
        score_distance_start_mode = "MID_PRE-FLARE_FLARE"

        if flare_graph_start_time ~= nil then
            preflare_graph_detection_time_s = math.max(
                0.0,
                preflare_sample.time - flare_graph_start_time
            )
            preflare_graph_detection_ra_ft =
                preflare_sample.agl * M_TO_FT
            preflare_graph_detection_peak_joystick_percent =
                preflare_peak_joystick_percent
            preflare_graph_detection_peak_fraction =
                preflare_peak_fraction_of_maximum
        end

        logMsg(string.format(
            "[Landing Monitor] Pre-flare detected at derivative zero: %.0f ft RA, t %.2f s, phase peak %.2f%% (%.0f%% of maximum %.2f%%; threshold %.2f%%).",
            (preflare_sample.agl or 0.0) * M_TO_FT,
            preflare_graph_detection_time_s or 0.0,
            preflare_peak_joystick_percent,
            preflare_peak_fraction_of_maximum * 100.0,
            maximum_joystick_percent,
            preflare_threshold_percent
        ))
    else
        preflare_active = false
        preflare_distance_m = 0.0
        flare_score_distance_m = flare_distance_m
        score_distance_start_agl_m = start_sample.agl
        score_distance_start_mode = "FLARE"
    end

    logMsg(string.format(
        "[Landing Monitor] Flare detected at effective onset: %.0f ft RA, t %.2f s, ascending phase %d/%d, phase peak %.2f%% (%.0f%% of maximum %.2f%%; threshold %.2f%%), onset %s (relative slope gate %.0f%% sustained %.2f s; zero lookback %.2f s).",
        (start_sample.agl or 0.0) * M_TO_FT,
        flare_graph_detection_time_s or 0.0,
        selected_flare_index,
        #ascending_phases,
        selected_flare.peak_value,
        flare_graph_detection_phase_peak_fraction * 100.0,
        maximum_joystick_percent,
        flare_threshold_percent,
        flare_onset_mode,
        FLARE_EFFECTIVE_SLOPE_FRACTION * 100.0,
        FLARE_EFFECTIVE_SLOPE_CONFIRM_S,
        FLARE_EFFECTIVE_ZERO_LOOKBACK_S
    ))

    return true
end

local function update_flare_tracking(now, on_ground)
    ------------------------------------------------------------------
    -- FINAL-APPROACH HISTORY RECORDER
    --
    -- Flare detection is intentionally not finalized in real time.
    -- While airborne below the configured analysis height, this function
    -- records the complete control and aircraft-response history.
    --
    -- At the first touchdown frame, the primary detector scans the entire
    -- stored sequence, identifies ascending joystick phases, selects the first
    -- phase exceeding 80 percent of the filtered approach maximum, then refines
    -- the reported onset with the sustained relative-slope gate.
    ------------------------------------------------------------------
    local current_pitch = tonumber(lr_pitch) or 0.0
    local current_yoke_pitch = tonumber(lr_yoke_pitch_ratio) or 0.0

    if on_ground then
        -- Perform the complete chronological analysis once, before clearing
        -- the stored approach history.
        if not previous_on_ground and not flare_active then
            detect_flare_from_complete_approach_history()
        end

        flare_detection_history = {}
        return
    end

    if lr_agl_m > FLARE_RESET_AGL_M and not landing_active then
        reset_flare_tracking()
    end

    if not flare_active
        and armed
        and lr_agl_m > 0.0
        and lr_agl_m <= FLARE_MAX_AGL_M
    then
        flare_detection_history[#flare_detection_history + 1] = {
            time = now,
            pitch = current_pitch,
            yoke_pitch = current_yoke_pitch,
            latitude = tonumber(lr_latitude) or 0.0,
            longitude = tonumber(lr_longitude) or 0.0,
            agl = tonumber(lr_agl_m) or 0.0,
            vspeed_fpm = (tonumber(lr_local_vy) or 0.0) * MPS_TO_FPM,
            ias = tonumber(lr_ias) or 0.0
        }

        -- Keep the complete sequence until touchdown. Do not remove early
        -- samples by elapsed time: the first derivative zero of a valid
        -- PRE-FLARE may occur more than eight seconds before touchdown.
    end

end

local function calculate_landing_score()
    -- Landing performance priority and maximum penalties:
    -- 1. Centerline deviation             : 30 points
    -- 2. Score-distance-to-touchdown       : 25 points
    -- 3. Crab angle beyond wind allowance : 20 points
    -- 4. Touchdown load (Peak G)           : 25 points
    --
    -- Vertical speed remains displayed and logged, but it does not create a
    -- separate score penalty. Landing Quality is also derived from Peak G.

    local centerline_penalty
    if result_runway_detected then
        local excess_centerline_m = math.max(
            0.0,
            math.abs(tonumber(result_centerline) or 0.0)
                - SCORE_CENTERLINE_FULL_CREDIT_M
        )
        centerline_penalty = math.min(
            SCORE_CENTERLINE_MAX_PENALTY,
            excess_centerline_m * SCORE_CENTERLINE_PENALTY_PER_M
        )
    else
        centerline_penalty = SCORE_CENTERLINE_UNAVAILABLE_PENALTY
    end

    -- Score-distance -> touchdown scoring. The start is FLARE when no
    -- PRE-FLARE exists, otherwise the midpoint between PRE-FLARE and FLARE.
    -- <=300 m : no penalty.
    -- >=800 m : maximum penalty (25 points).
    local flare_distance_penalty = math.min(
        25.0,
        math.max(
            0.0,
            (tonumber(result_score_flare_distance_m) or 0.0) - 300.0
        ) * 25.0 / 500.0
    )

    local absolute_crosswind_kt =
        result_runway_detected
            and math.abs(tonumber(result_crosswind) or 0.0)
            or 0.0
    local crab_allowance_deg

    if absolute_crosswind_kt < SCORE_CRAB_LOW_CROSSWIND_LIMIT_KT then
        crab_allowance_deg = SCORE_CRAB_LOW_ALLOWANCE_DEG
    elseif absolute_crosswind_kt <= SCORE_CRAB_HIGH_CROSSWIND_LIMIT_KT then
        crab_allowance_deg = SCORE_CRAB_MEDIUM_ALLOWANCE_DEG
    else
        crab_allowance_deg = SCORE_CRAB_HIGH_ALLOWANCE_DEG
    end

    local excess_crab_deg = math.max(
        0.0,
        math.abs(tonumber(result_crab) or 0.0) - crab_allowance_deg
    )
    local crab_penalty = math.min(
        SCORE_CRAB_MAX_PENALTY,
        excess_crab_deg * SCORE_CRAB_PENALTY_PER_DEG
    )

    local touchdown_load_g = math.max(
        0.0,
        tonumber(result_g) or 0.0
    )
    local touchdown_load_span_g = math.max(
        0.000001,
        SCORE_TOUCHDOWN_LOAD_MAX_PENALTY_G
            - SCORE_TOUCHDOWN_LOAD_FULL_CREDIT_G
    )
    local touchdown_load_penalty = math.min(
        SCORE_TOUCHDOWN_LOAD_MAX_PENALTY,
        math.max(
            0.0,
            touchdown_load_g - SCORE_TOUCHDOWN_LOAD_FULL_CREDIT_G
        ) * SCORE_TOUCHDOWN_LOAD_MAX_PENALTY / touchdown_load_span_g
    )

    local raw_score =
        100.0
        - centerline_penalty
        - flare_distance_penalty
        - crab_penalty
        - touchdown_load_penalty

    result_landing_score = round(
        math.max(0.0, math.min(100.0, raw_score))
    )
end

local function atan2(y, x)
    if x > 0.0 then
        return math.atan(y / x)
    elseif x < 0.0 and y >= 0.0 then
        return math.atan(y / x) + math.pi
    elseif x < 0.0 and y < 0.0 then
        return math.atan(y / x) - math.pi
    elseif x == 0.0 and y > 0.0 then
        return math.pi * 0.5
    elseif x == 0.0 and y < 0.0 then
        return -math.pi * 0.5
    end

    return 0.0
end

local function heading_between_points(lat_one, lon_one, lat_two, lon_two)
    local east_m, north_m =
        local_offset_m(lat_one, lon_one, lat_two, lon_two)

    local heading = math.deg(atan2(east_m, north_m))

    if heading < 0.0 then
        heading = heading + 360.0
    end

    return heading
end

local function distance_to_runway_segment_m(runway, latitude, longitude)
    local end_two_east, end_two_north =
        local_offset_m(
            runway.lat_one,
            runway.lon_one,
            runway.lat_two,
            runway.lon_two
        )

    local aircraft_east, aircraft_north =
        local_offset_m(
            runway.lat_one,
            runway.lon_one,
            latitude,
            longitude
        )

    local runway_length_squared =
        end_two_east * end_two_east
        + end_two_north * end_two_north

    if runway_length_squared < 1.0 then
        return math.huge
    end

    local projection =
        (aircraft_east * end_two_east + aircraft_north * end_two_north)
        / runway_length_squared

    projection = clamp(projection, 0.0, 1.0)

    local closest_east = projection * end_two_east
    local closest_north = projection * end_two_north

    local difference_east = aircraft_east - closest_east
    local difference_north = aircraft_north - closest_north

    return math.sqrt(
        difference_east * difference_east
        + difference_north * difference_north
    )
end

local function runway_query_spatial_candidates(latitude, longitude)
    local latitude_cell = math.floor(
        latitude / RUNWAY_SPATIAL_CELL_DEG
    )
    local longitude_cell = math.floor(
        longitude / RUNWAY_SPATIAL_CELL_DEG
    )
    local primary_key = runway_spatial_cell_key(
        latitude_cell,
        longitude_cell
    )
    local primary_bucket = runway_spatial_index[primary_key]

    if primary_bucket ~= nil then
        return primary_bucket
    end

    -- Defensive boundary fallback. The expanded runway bounding boxes should
    -- normally make the primary bucket sufficient, but the eight neighbours
    -- protect against malformed coordinates and floating-point cell edges.
    local candidates = {}
    local seen = {}

    for latitude_offset = -1, 1 do
        for longitude_offset = -1, 1 do
            local key = runway_spatial_cell_key(
                latitude_cell + latitude_offset,
                longitude_cell + longitude_offset
            )
            local bucket = runway_spatial_index[key]

            if bucket ~= nil then
                for _, runway in ipairs(bucket) do
                    if not seen[runway] then
                        candidates[#candidates + 1] = runway
                        seen[runway] = true
                    end
                end
            end
        end
    end

    return candidates
end

local function runway_track_alignment_error_deg(runway, ground_track_deg)
    local heading_one = heading_between_points(
        runway.lat_one,
        runway.lon_one,
        runway.lat_two,
        runway.lon_two
    )
    local heading_two = (heading_one + 180.0) % 360.0

    return math.min(
        math.abs(normalize_angle_180(ground_track_deg - heading_one)),
        math.abs(normalize_angle_180(ground_track_deg - heading_two))
    )
end

local function runway_preselect_exact_candidates(
    spatial_candidates,
    latitude,
    longitude,
    ground_track_deg
)
    local ranked = {}
    local aligned_count = 0

    for _, runway in ipairs(spatial_candidates) do
        local alignment_error = runway_track_alignment_error_deg(
            runway,
            ground_track_deg
        )

        if alignment_error <= RUNWAY_TRACK_ALIGNMENT_LIMIT_DEG then
            aligned_count = aligned_count + 1
            local midpoint_distance = runway_approximate_distance_m(
                latitude,
                longitude,
                runway.mid_lat or latitude,
                runway.mid_lon or longitude
            )
            local segment_lower_bound = math.max(
                0.0,
                midpoint_distance - (runway.half_length_m or 0.0)
            )

            ranked[#ranked + 1] = {
                runway = runway,
                rank = segment_lower_bound + alignment_error * 2.0
            }
        end
    end

    -- Do not lose detection if an aircraft reports an unreliable ground track
    -- at the first contact frame. In that rare case, rank all local runways by
    -- geometry only instead of falling back to a worldwide scan.
    if aligned_count == 0 then
        for _, runway in ipairs(spatial_candidates) do
            local midpoint_distance = runway_approximate_distance_m(
                latitude,
                longitude,
                runway.mid_lat or latitude,
                runway.mid_lon or longitude
            )
            ranked[#ranked + 1] = {
                runway = runway,
                rank = math.max(
                    0.0,
                    midpoint_distance - (runway.half_length_m or 0.0)
                )
            }
        end
    end

    table.sort(ranked, function(first, second)
        if first.rank == second.rank then
            return (first.runway.source_priority or math.huge)
                < (second.runway.source_priority or math.huge)
        end

        return first.rank < second.rank
    end)

    local exact_candidates = {}
    local exact_count = math.min(
        #ranked,
        RUNWAY_EXACT_CANDIDATE_LIMIT
    )

    for index = 1, exact_count do
        exact_candidates[index] = ranked[index].runway
    end

    return exact_candidates
end

local function detect_nearest_runway(latitude, longitude, ground_track_deg)
    if not runway_database_ready then
        return nil
    end

    local numeric_latitude = tonumber(latitude)
    local numeric_longitude = tonumber(longitude)
    local numeric_ground_track = tonumber(ground_track_deg) or 0.0

    if numeric_latitude == nil or numeric_longitude == nil then
        return nil
    end

    local spatial_candidates = runway_query_spatial_candidates(
        numeric_latitude,
        numeric_longitude
    )
    local exact_candidates = runway_preselect_exact_candidates(
        spatial_candidates,
        numeric_latitude,
        numeric_longitude,
        numeric_ground_track
    )
    local nearest_runway = nil
    local nearest_distance = RUNWAY_DETECTION_MAX_DISTANCE_M

    for _, runway in ipairs(exact_candidates) do
        local distance = distance_to_runway_segment_m(
            runway,
            numeric_latitude,
            numeric_longitude
        )

        if distance < nearest_distance then
            nearest_distance = distance
            nearest_runway = runway
        end
    end

    if nearest_runway == nil then
        logMsg(string.format(
            "[Landing Monitor] No runway within %.0f m: %d spatial candidate(s), %d exact segment check(s).",
            RUNWAY_DETECTION_MAX_DISTANCE_M,
            #spatial_candidates,
            #exact_candidates
        ))
        return nil
    end

    local heading_one = heading_between_points(
        nearest_runway.lat_one,
        nearest_runway.lon_one,
        nearest_runway.lat_two,
        nearest_runway.lon_two
    )
    local heading_two = (heading_one + 180.0) % 360.0
    local difference_one = math.abs(
        normalize_angle_180(numeric_ground_track - heading_one)
    )
    local difference_two = math.abs(
        normalize_angle_180(numeric_ground_track - heading_two)
    )
    local detected = {
        airport = nearest_runway.airport,
        distance = nearest_distance,
        source_path = nearest_runway.source_path or "",
        source_priority = nearest_runway.source_priority or 0,
        spatial_candidate_count = #spatial_candidates,
        exact_candidate_count = #exact_candidates
    }

    if difference_one <= difference_two then
        detected.name = nearest_runway.runway_one
        detected.heading = heading_one
        detected.reference_lat = nearest_runway.lat_one
        detected.reference_lon = nearest_runway.lon_one
    else
        detected.name = nearest_runway.runway_two
        detected.heading = heading_two
        detected.reference_lat = nearest_runway.lat_two
        detected.reference_lon = nearest_runway.lon_two
    end

    return detected
end

local function calculate_centerline_offset_m(runway)
    if runway == nil then
        return 0.0
    end

    local aircraft_east, aircraft_north =
        local_offset_m(
            runway.reference_lat,
            runway.reference_lon,
            lr_latitude,
            lr_longitude
        )

    local runway_rad = math.rad(runway.heading)

    -- Unit vector pointing to the right side of the selected landing direction.
    local right_east = math.cos(runway_rad)
    local right_north = -math.sin(runway_rad)

    return
        aircraft_east * right_east
        + aircraft_north * right_north
end


local function calculate_vertical_impact_energy_j(mass_kg, landing_rate_fpm)
    -- Estimate the vertical kinetic energy immediately before touchdown:
    -- E = 0.5 * m * v^2
    --
    -- This is the aircraft's total vertical translational kinetic energy.
    -- It is not the exact energy absorbed by each landing-gear assembly.
    local vertical_speed_mps =
        math.abs(landing_rate_fpm) * 0.00508

    return
        0.5
        * math.max(mass_kg or 0.0, 0.0)
        * vertical_speed_mps
        * vertical_speed_mps
end

local function classify_landing(peak_g)
    local touchdown_load_g = math.max(0.0, tonumber(peak_g) or 0.0)

    if touchdown_load_g <= LANDING_QUALITY_VERY_SMOOTH_MAX_G then
        return "Very Smooth"
    elseif touchdown_load_g <= LANDING_QUALITY_SMOOTH_MAX_G then
        return "Smooth"
    elseif touchdown_load_g <= LANDING_QUALITY_GOOD_MAX_G then
        return "Good"
    elseif touchdown_load_g <= LANDING_QUALITY_FIRM_MAX_G then
        return "Firm"
    elseif touchdown_load_g <= LANDING_QUALITY_HARD_MAX_G then
        return "Hard"
    end

    return "Very Hard"
end

local function estimate_touchdown_fpm(vy_before, vy_after)
    local factor = 0.5
    local delta = vy_after - vy_before

    if math.abs(delta) > 0.0001 then
        factor = clamp((-vy_before) / delta, 0.0, 1.0)
    end

    -- Favor the vertical speed immediately before the landing gear absorbs the impact.
    local pre_contact_weight = clamp(factor, 0.0, 0.35)
    local estimated_vy = vy_before + ((vy_after - vy_before) * pre_contact_weight)

    ------------------------------------------------------------------
    -- SIGNED / RELATIVE VERTICAL SPEED
    --
    -- X-Plane local_vy is already signed:
    --   negative = descent
    --   positive = climb
    --
    -- Keep this physical sign for the HUD, landing summary, graph and CSV.
    -- No absolute value and no sign inversion are applied here.
    ------------------------------------------------------------------
    return estimated_vy * MPS_TO_FPM
end

local function calculate_crab_angle()
    -- Sign convention:
    -- positive = nose right of the ground track;
    -- negative = nose left of the ground track.
    return normalize_angle_180(lr_heading_true - lr_ground_track_true)
end


function update_trajectory_force_display(now)
    ------------------------------------------------------------------
    -- AERODYNAMIC FORCES IN THE FLIGHT-PATH REFERENCE FRAME
    --
    -- X-Plane provides aerodynamic axial and normal forces in the aircraft
    -- body reference frame. Rotating these components through angle of attack
    -- alpha resolves the force into flight-path axes:
    --
    -- X-Plane's normal-force axis convention requires the following
    -- orthogonal rotation into the longitudinal flight-path frame:
    --
    --     Lift = -Faxial_aero * sin(alpha)
    --            + Fnormal_aero * cos(alpha)
    --
    --     Axial_aero_flight_path = Faxial_aero * cos(alpha)
    --                                + Fnormal_aero * sin(alpha)
    --
    -- Drag is the magnitude of the aerodynamic force parallel to the flight
    -- path. This direct force transformation avoids the former TAS-derivative
    -- reconstruction and its sensitivity to gusts, aircraft mass and filter
    -- delay.
    --
    -- Propulsive force is supplied along the aircraft longitudinal axis.
    -- Its component parallel to the flight path is therefore approximated by:
    --
    --     Thrust_flight_path = Faxial_prop * cos(alpha)
    --
    -- Lift, Thrust and Drag are all expressed in kN and filtered identically.
    ------------------------------------------------------------------
    local aoa_rad = math.rad(tonumber(lr_aoa_deg) or 0.0)
    local sin_aoa = math.sin(aoa_rad)
    local cos_aoa = math.cos(aoa_rad)

    local faxial_aero_n = tonumber(lr_force_axial_aero_n) or 0.0
    local fnormal_aero_n = tonumber(lr_force_normal_aero_n) or 0.0
    local faxial_prop_n = tonumber(lr_force_axial_prop_n) or 0.0

    local raw_lift_kn = math.abs(
        -faxial_aero_n * sin_aoa
        + fnormal_aero_n * cos_aoa
    ) / 1000.0

    local raw_drag_kn = math.abs(
        faxial_aero_n * cos_aoa
        + fnormal_aero_n * sin_aoa
    ) / 1000.0

    local raw_thrust_kn = math.abs(
        faxial_prop_n * cos_aoa
    ) / 1000.0

    if not trajectory_force_filter_initialized then
        trajectory_filtered_lift_kn = raw_lift_kn
        trajectory_filtered_thrust_kn = raw_thrust_kn
        trajectory_filtered_drag_kn = raw_drag_kn
        trajectory_displayed_lift_kn = raw_lift_kn
        trajectory_displayed_thrust_kn = raw_thrust_kn
        trajectory_displayed_drag_kn = raw_drag_kn
        trajectory_force_last_display_time = now
        trajectory_force_filter_initialized = true
        return
    end

    -- Apply the same exponential moving average to all force components.
    trajectory_filtered_lift_kn =
        trajectory_filtered_lift_kn
        + FORCE_FILTER_ALPHA
        * (raw_lift_kn - trajectory_filtered_lift_kn)

    trajectory_filtered_thrust_kn =
        trajectory_filtered_thrust_kn
        + FORCE_FILTER_ALPHA
        * (raw_thrust_kn - trajectory_filtered_thrust_kn)

    trajectory_filtered_drag_kn =
        trajectory_filtered_drag_kn
        + FORCE_FILTER_ALPHA
        * (raw_drag_kn - trajectory_filtered_drag_kn)

    -- Transfer the three filtered values to the HUD at the same instant.
    if trajectory_force_last_display_time == nil
        or (now - trajectory_force_last_display_time)
            >= FORCE_DISPLAY_INTERVAL_S
    then
        trajectory_displayed_lift_kn = trajectory_filtered_lift_kn
        trajectory_displayed_thrust_kn = trajectory_filtered_thrust_kn
        trajectory_displayed_drag_kn = trajectory_filtered_drag_kn
        trajectory_force_last_display_time = now
    end
end

local function update_acceleration_data()
    local raw_axial_g = (lr_g_axial or 0.0) * AXIAL_G_SIGN
    local raw_side_g = lr_g_side or 0.0
    local raw_vertical_g = lr_g_normal or 1.0

    if math.abs(raw_axial_g) < 0.003 then raw_axial_g = 0.0 end
    if math.abs(raw_side_g) < 0.003 then raw_side_g = 0.0 end

    filtered_axial_g =
        filtered_axial_g
        + ACCEL_FILTER_ALPHA * (raw_axial_g - filtered_axial_g)

    filtered_side_g =
        filtered_side_g
        + ACCEL_FILTER_ALPHA * (raw_side_g - filtered_side_g)

    filtered_vertical_g =
        filtered_vertical_g
        + ACCEL_FILTER_ALPHA * (raw_vertical_g - filtered_vertical_g)

    total_acceleration_g = math.sqrt(
        filtered_axial_g * filtered_axial_g
        + filtered_side_g * filtered_side_g
        + filtered_vertical_g * filtered_vertical_g
    )

    if g_extrema_tracking_active then
        if flight_max_total_g == nil
            or total_acceleration_g > flight_max_total_g
        then
            flight_max_total_g = total_acceleration_g
        end

        if flight_max_axial_g == nil
            or filtered_axial_g > flight_max_axial_g
        then
            flight_max_axial_g = filtered_axial_g
        end

        if flight_min_axial_g == nil
            or filtered_axial_g < flight_min_axial_g
        then
            flight_min_axial_g = filtered_axial_g
        end
    end
end


local function sanitize_filename(value)
    local text_value = tostring(value or "UnknownAircraft")
    text_value = string.gsub(text_value, "[^%w%-%_%.]", "_")

    if text_value == "" then
        text_value = "UnknownAircraft"
    end

    return text_value
end

----------------------------------------------------------------------
-- CSV SEPARATOR SETTINGS
----------------------------------------------------------------------

local CSV_SEPARATOR_COMMA = 1
local CSV_SEPARATOR_SEMICOLON = 2
local CSV_SEPARATOR_TAB = 3

local csv_separator_choice = CSV_SEPARATOR_SEMICOLON
local CSV_SETTINGS_FILE = "LandingMonitor_CSV_Settings.cfg"

local function csv_separator_value()
    if csv_separator_choice == CSV_SEPARATOR_COMMA then
        return ","
    elseif csv_separator_choice == CSV_SEPARATOR_TAB then
        return "\t"
    end
    return ";"
end

local function csv_separator_label()
    if csv_separator_choice == CSV_SEPARATOR_COMMA then
        return "Comma (,)"
    elseif csv_separator_choice == CSV_SEPARATOR_TAB then
        return "Tab"
    end
    return "Semicolon (;)"
end

local function csv_separator_tag()
    if csv_separator_choice == CSV_SEPARATOR_COMMA then
        return "comma"
    elseif csv_separator_choice == CSV_SEPARATOR_TAB then
        return "tab"
    end
    return "semicolon"
end

local function csv_settings_path()
    return (SCRIPT_DIRECTORY or "") .. CSV_SETTINGS_FILE
end

local function save_csv_separator_setting()
    local file = io.open(csv_settings_path(), "w")
    if file == nil then
        logMsg("[Landing Monitor] Unable to save CSV separator setting.")
        return
    end

    file:write(tostring(csv_separator_choice), "\n")
    file:close()
end

local function load_csv_separator_setting()
    local file = io.open(csv_settings_path(), "r")
    if file == nil then
        return
    end

    local value = tonumber(file:read("*l"))
    file:close()

    if value == CSV_SEPARATOR_COMMA
        or value == CSV_SEPARATOR_SEMICOLON
        or value == CSV_SEPARATOR_TAB
    then
        csv_separator_choice = value
    end
end

local function select_csv_separator(value)
    csv_separator_choice = value
    save_csv_separator_setting()
end

local function csv_escape(value)
    local text_value = tostring(value or "")
    local separator = csv_separator_value()

    local must_quote =
        string.find(text_value, '"', 1, true) ~= nil
        or string.find(text_value, "\n", 1, true) ~= nil
        or string.find(text_value, "\r", 1, true) ~= nil
        or string.find(text_value, separator, 1, true) ~= nil

    if must_quote then
        text_value = '"' .. string.gsub(text_value, '"', '""') .. '"'
    end

    return text_value
end

local function append_landing_log()
    -- FlyWithLua normally provides AIRCRAFT_FILENAME.
    -- A separate CSV file is created for each aircraft.
    local aircraft_name = AIRCRAFT_FILENAME or "UnknownAircraft"
    local safe_aircraft_name = sanitize_filename(aircraft_name)

    local log_path =
        SCRIPT_DIRECTORY
        .. "LandingLog_v9_"
        .. csv_separator_tag()
        .. "_"
        .. safe_aircraft_name
        .. ".csv"

    local file_exists = false
    local existing_file = io.open(log_path, "r")

    if existing_file ~= nil then
        file_exists = true
        existing_file:close()
    end

    local log_file = io.open(log_path, "a")

    if log_file == nil then
        logMsg(
            "[Landing Monitor] Unable to open landing log: "
            .. log_path
        )
        return
    end

    if not file_exists then
        local header = {
            "Date", "Time", "Aircraft", "LandingRateFPM",
            "VerticalImpactEnergyJ", "VerticalImpactEnergyKJ", "PeakG",
            "PitchDeg", "RollDeg", "IASKt", "CrabAngleDeg",
            "AirportICAO", "Runway", "RunwayTrueHeadingDeg",
            "CenterlineOffsetM", "LandingQuality",
            "HeadwindKt", "CrosswindKt", "WindSpeedKt",
            "WindDirectionDeg", "MaxWind30sKt",
            "GroundSpeedKt", "HeadingErrorDeg", "TrackErrorDeg",
            "TouchdownDistanceM", "TouchdownDistanceFt",
            "PreFlareDetected", "PreFlareHeightM", "PreFlareHeightFt",
            "PreFlareToFlareSec", "PreFlarePeakJoystickPercent",
            "FlareHeightM", "FlareHeightFt", "FlareIASkt",
            "FlareVerticalSpeedFPM", "FlarePitchChangeDeg",
            "FlareDescentReductionFPM", "FlareDurationSec",
            "FlareToTouchdownDistanceM", "FlareToTouchdownDistanceFt",
            "ScoreDistanceStartMode", "ScoreDistanceStartHeightM",
            "ScoreDistanceStartHeightFt", "ScoreDistanceToTouchdownM",
            "ScoreDistanceToTouchdownFt", "BounceCount", "LandingScore",
            "MaxAbsoluteLongitudinalG", "MinAbsoluteLongitudinalG"
        }

        log_file:write(
            table.concat(header, csv_separator_value()) .. "\n"
        )
    end

    local centerline_value = ""

    if result_runway_detected then
        centerline_value = string.format("%.2f", result_centerline)
    end

    local max_absolute_g = ""
    local min_absolute_g = ""

    if flight_max_axial_g ~= nil then
        max_absolute_g = string.format("%.4f", flight_max_axial_g)
    end

    if flight_min_axial_g ~= nil then
        min_absolute_g = string.format("%.4f", flight_min_axial_g)
    end

    local row = {
        os.date("%Y-%m-%d"),
        os.date("%H:%M:%S"),
        aircraft_name,
        tostring(result_fpm),
        string.format("%.0f", result_vertical_impact_energy_j),
        string.format("%.3f", result_vertical_impact_energy_kj),
        string.format("%.3f", result_g),
        string.format("%.2f", result_pitch),
        string.format("%.2f", result_roll),
        string.format("%.1f", result_ias),
        string.format("%.2f", result_crab),
        result_airport_icao,
        result_runway_name,
        result_runway_detected
            and string.format("%.2f", result_runway_heading_deg)
            or "",
        centerline_value,
        classify_landing(result_g),
        result_runway_detected
            and string.format("%.1f", result_headwind)
            or "",
        result_runway_detected
            and string.format("%.1f", result_crosswind)
            or "",
        string.format("%.1f", result_wind_speed_kt),
        string.format("%.1f", result_wind_direction_deg),
        string.format("%.1f", result_max_wind_30s_kt),
        string.format("%.1f", result_groundspeed_kt),
        result_runway_detected
            and string.format("%.2f", result_heading_error)
            or "",
        result_runway_detected
            and string.format("%.2f", result_track_error)
            or "",
        result_runway_detected
            and string.format("%.2f", result_touchdown_distance_m)
            or "",
        result_runway_detected
            and string.format("%.2f", result_touchdown_distance_m * M_TO_FT)
            or "",
        result_preflare_detected and "1" or "0",
        result_preflare_detected
            and string.format("%.2f", result_preflare_height_m)
            or "",
        result_preflare_detected
            and string.format("%.2f", result_preflare_height_m * M_TO_FT)
            or "",
        result_preflare_detected
            and string.format("%.2f", result_preflare_lead_time_s)
            or "",
        result_preflare_detected
            and string.format("%.2f", result_preflare_peak_joystick_percent)
            or "",
        string.format("%.2f", result_flare_height_m),
        string.format("%.2f", result_flare_height_m * M_TO_FT),
        string.format("%.1f", result_flare_ias_kt),
        string.format("%.1f", result_flare_vspeed_fpm),
        string.format("%.2f", result_flare_pitch_change_deg),
        string.format("%.1f", result_flare_descent_reduction_fpm),
        string.format("%.2f", result_flare_duration_s),
        string.format("%.2f", result_flare_distance_m),
        string.format("%.2f", result_flare_distance_m * M_TO_FT),
        result_score_distance_start_mode,
        string.format("%.2f", result_score_distance_start_agl_m),
        string.format("%.2f", result_score_distance_start_agl_m * M_TO_FT),
        string.format("%.2f", result_score_flare_distance_m),
        string.format("%.2f", result_score_flare_distance_m * M_TO_FT),
        tostring(result_bounce_count),
        tostring(result_landing_score),
        max_absolute_g,
        min_absolute_g
    }

    for index = 1, #row do
        row[index] = csv_escape(row[index])
    end

    log_file:write(table.concat(row, csv_separator_value()) .. "\n")
    log_file:close()

    logMsg(
        "[Landing Monitor] Landing saved to "
        .. log_path
    )
end

local function finalize_touchdown_result()
    result_fpm = first_touch_fpm
    result_vertical_impact_energy_j =
        calculate_vertical_impact_energy_j(
            aircraft_total_mass_kg,
            result_fpm
        )
    result_vertical_impact_energy_kj =
        result_vertical_impact_energy_j / 1000.0
    result_g = peak_g

    result_pitch = touchdown_pitch
    result_roll = touchdown_roll
    result_aoa = touchdown_aoa
    result_ias = touchdown_ias
    result_crab = touchdown_crab
    result_centerline = touchdown_centerline
    result_groundspeed_kt = touchdown_groundspeed_kt
    result_heading_error = touchdown_heading_error
    result_track_error = touchdown_track_error
    result_touchdown_distance_m = touchdown_distance_from_threshold_m
    result_bounce_count = bounce_count
end

local function finalize_runway_result()
    result_runway_detected = (detected_runway_heading_deg ~= nil)
    result_airport_icao = detected_airport_icao
    result_runway_name = detected_runway_name
    result_runway_heading_deg = detected_runway_heading_deg or 0.0

    ------------------------------------------------------------------
    -- WIND AT TOUCHDOWN
    --
    -- Freeze the aircraft-local wind values when the landing result is
    -- finalized. The 30-second value is the maximum wind speed observed
    -- during the rolling history immediately preceding touchdown.
    ------------------------------------------------------------------
    result_wind_speed_kt = math.max(
        0.0,
        tonumber(wind_speed_kt) or 0.0
    )
    result_wind_direction_deg =
        (tonumber(wind_direction_deg) or 0.0) % 360.0
    result_max_wind_30s_kt = math.max(
        result_wind_speed_kt,
        tonumber(max_wind_speed_30s) or 0.0
    )

    if result_runway_detected then
        result_headwind, result_crosswind =
            calculate_wind_components(result_runway_heading_deg)
    else
        result_headwind = 0.0
        result_crosswind = 0.0
    end
end

local function finalize_flare_result()
    result_flare_height_m = flare_start_agl_m
    result_flare_duration_s =
        flare_start_time ~= nil
        and math.max(0.0, first_touch_time - flare_start_time)
        or 0.0
    result_flare_vspeed_fpm = flare_start_vspeed_fpm
    result_flare_ias_kt = flare_start_ias_kt
    result_flare_pitch_change_deg =
        touchdown_pitch - flare_start_pitch_deg
    result_flare_descent_reduction_fpm = math.max(
        0.0,
        math.abs(flare_start_vspeed_fpm) - math.abs(first_touch_fpm)
    )
    result_flare_distance_m = flare_distance_m
    result_score_flare_distance_m = flare_score_distance_m
    result_score_distance_start_agl_m = score_distance_start_agl_m
    result_score_distance_start_mode = score_distance_start_mode

    result_preflare_detected = preflare_active
    result_preflare_height_m =
        preflare_active and preflare_start_agl_m or 0.0
    result_preflare_lead_time_s =
        preflare_active
            and preflare_start_time ~= nil
            and flare_start_time ~= nil
        and math.max(0.0, flare_start_time - preflare_start_time)
        or 0.0
    result_preflare_peak_joystick_percent =
        preflare_active and preflare_peak_joystick_percent or 0.0
end

local function log_finalized_result()
    local centerline_text = "N/A"

    if result_runway_detected then
        centerline_text = string.format("%.1f m", result_centerline)
    end

    logMsg(string.format(
        "[Landing Monitor] %d ft/min | %.1f kJ vertical energy | %.2f g | %s RWY %s | pitch %.1f deg | roll %.1f deg | IAS %.0f kt | crab %.1f deg | centerline %s | score distance %.0f m from %s",
        result_fpm,
        result_vertical_impact_energy_kj,
        result_g,
        result_runway_detected and result_airport_icao or "N/A",
        result_runway_detected and result_runway_name or "N/A",
        result_pitch,
        result_roll,
        result_ias,
        result_crab,
        centerline_text,
        result_score_flare_distance_m,
        result_score_distance_start_mode
    ))
end

local function reset_after_landing()
    landing_active = false
    candidate_active = false
    bounce_airborne_since = nil
    peak_g_capture_end_time = nil
    g_extrema_tracking_active = false
    reset_flare_tracking()
end

local function finalize_result()
    finalize_touchdown_result()
    finalize_runway_result()
    finalize_flare_result()

    calculate_landing_score()
    result_ready = true

    -- A fresh landing result is now available. Wait for the parking brake
    -- before automatically presenting the score and detailed flare analysis.
    post_landing_windows_armed = true
    post_landing_parking_brake_latched = false
    post_landing_deferred_open_requested = false
    post_landing_auto_open_disabled_logged = false
    post_landing_auto_open_last_attempt_time = nil
    post_landing_auto_open_attempts = 0

    logMsg(
        "[Landing Monitor] Post-landing automatic display armed; waiting for parking brake."
    )

    append_landing_log()
    log_finalized_result()
    reset_after_landing()
end



function landing_monitor_destroy_window(window_handle)
    if window_handle == nil then
        return true
    end

    if float_wnd_destroy == nil then
        logMsg(
            "[Landing Monitor] Unable to close floating window: float_wnd_destroy is unavailable."
        )
        return false
    end

    local destroyed = pcall(float_wnd_destroy, window_handle)

    if not destroyed then
        logMsg(
            "[Landing Monitor] Floating-window destroy request failed."
        )
    end

    return destroyed
end

function landing_monitor_parking_brake_values()
    -- Read both X-Plane datarefs because aircraft and plugin combinations do
    -- not always publish both values identically.
    local flightmodel_ratio =
        tonumber(lr_parking_brake_ratio) or 0.0
    local cockpit_ratio =
        tonumber(lr_parking_brake_ratio_cockpit) or 0.0
    local effective_ratio =
        math.max(flightmodel_ratio, cockpit_ratio)

    return flightmodel_ratio, cockpit_ratio, effective_ratio
end

function update_post_landing_window_trigger(on_ground, now)
    ------------------------------------------------------------------
    -- LATCHED AND DEFERRED POST-LANDING AUTOMATIC DISPLAY
    --
    -- Parking-brake application is latched after a finalized landing. Once
    -- latched, temporary dataref changes or an immediate brake release cannot
    -- cancel the automatic request before both windows have been confirmed.
    --
    -- Window creation is requested through a dedicated flag and performed by
    -- lr_process_deferred_window_actions() at the beginning of the following
    -- normal flight-loop frame, outside every ImGui builder callback.
    ------------------------------------------------------------------
    if not post_landing_windows_armed or not result_ready then
        return
    end

    if not on_ground then
        return
    end

    local flightmodel_ratio, cockpit_ratio, effective_ratio =
        landing_monitor_parking_brake_values()

    if effective_ratio >= POST_LANDING_PARKING_BRAKE_THRESHOLD then
        if not post_landing_parking_brake_latched then
            logMsg(string.format(
                "[Landing Monitor] Parking brake latched for automatic display (flightmodel %.2f, cockpit %.2f).",
                flightmodel_ratio,
                cockpit_ratio
            ))
        end

        post_landing_parking_brake_latched = true
    end

    if not post_landing_parking_brake_latched then
        return
    end

    if not auto_open_post_landing_windows then
        if not post_landing_auto_open_disabled_logged then
            logMsg(string.format(
                "[Landing Monitor] Parking brake applied (flightmodel %.2f, cockpit %.2f): automatic Landing/Flare display is disabled in UI settings.",
                flightmodel_ratio,
                cockpit_ratio
            ))
            post_landing_auto_open_disabled_logged = true
        end
        return
    end

    local landing_window_ready = (lr_window ~= nil)
    local flare_window_ready = (flare_graph_window ~= nil)

    if landing_window_ready and flare_window_ready then
        post_landing_windows_armed = false
        post_landing_parking_brake_latched = false
        post_landing_deferred_open_requested = false
        post_landing_auto_open_last_attempt_time = nil

        logMsg(string.format(
            "[Landing Monitor] Landing Monitor and Flare Analysis automatic opening confirmed after %d deferred attempt(s) (flightmodel brake %.2f, cockpit brake %.2f).",
            post_landing_auto_open_attempts,
            flightmodel_ratio,
            cockpit_ratio
        ))
        return
    end

    local current_time = tonumber(now) or tonumber(lr_time) or 0.0

    if post_landing_auto_open_last_attempt_time ~= nil
        and (current_time - post_landing_auto_open_last_attempt_time)
            < POST_LANDING_AUTO_OPEN_RETRY_INTERVAL_S
    then
        return
    end

    post_landing_auto_open_last_attempt_time = current_time
    post_landing_auto_open_attempts =
        post_landing_auto_open_attempts + 1
    post_landing_deferred_open_requested = true

    logMsg(string.format(
        "[Landing Monitor] Dedicated automatic display request queued on attempt %d (Landing Monitor %s, Flare Analysis %s; flightmodel brake %.2f, cockpit brake %.2f).",
        post_landing_auto_open_attempts,
        landing_window_ready and "already open" or "required",
        flare_window_ready and "already open" or "required",
        flightmodel_ratio,
        cockpit_ratio
    ))
end

----------------------------------------------------------------------
-- PER-FRAME LANDING DETECTION
-- Called through do_every_frame(): landing rate is frozen at the first
-- airborne-to-ground transition, while Peak G is sampled on every frame
-- for 0.75 seconds after that transition.
----------------------------------------------------------------------

function landing_monitor_update()
    -- Execute floating-window operations outside ImGui builder callbacks.
    lr_process_deferred_window_actions()

    local now = lr_time
    local current_vy = lr_local_vy
    local on_ground = (tonumber(lr_on_ground) or 0.0) ~= 0.0

    update_acceleration_data()
    update_trajectory_force_display(now)

    -- Maintain a rolling 30-second wind history for the landing log.
    -- Sampling is performed every frame, while old entries are discarded.
    update_wind_history(now)

    update_flare_tracking(now, on_ground)
    update_flare_graph_capture(now, on_ground)

    if previous_time == nil then
        previous_time = now
        previous_vy = current_vy
        previous_on_ground = on_ground
        return
    end

    if not on_ground and not landing_active then
        if airborne_since == nil then airborne_since = now end

        if (now - airborne_since) >= AIRBORNE_ARM_DELAY then
            if not armed and not g_extrema_tracking_active then
                flight_max_total_g = total_acceleration_g
                flight_max_axial_g = filtered_axial_g
                flight_min_axial_g = filtered_axial_g
                g_extrema_tracking_active = true
            end

            armed = true
        end
    elseif on_ground and not landing_active then
        airborne_since = nil
    end

    -- Detect the first airborne-to-ground transition.
    if armed
        and not previous_on_ground
        and on_ground
        and previous_vy ~= nil
    then
        candidate_active = true
        candidate_time = now
        touchdown_candidate_fpm = estimate_touchdown_fpm(previous_vy, current_vy)

        -- Freeze touchdown parameters on the first detected contact frame.
        touchdown_pitch = lr_pitch
        touchdown_roll = lr_roll
        touchdown_aoa = lr_aoa_deg
        touchdown_ias = lr_ias
        touchdown_crab = calculate_crab_angle()

        detected_runway = detect_nearest_runway(
            lr_latitude,
            lr_longitude,
            lr_ground_track_true
        )

        if detected_runway ~= nil then
            detected_airport_icao = detected_runway.airport or ""
            detected_runway_name = detected_runway.name or ""
            detected_runway_heading_deg = detected_runway.heading
            touchdown_centerline =
                calculate_centerline_offset_m(detected_runway)

            logMsg(string.format(
                "[Landing Monitor] Runway selected: %s RWY %s | source priority %d | spatial candidates %d | exact segment checks %d/%d | segment distance %.1f m | apt.dat: %s",
                detected_airport_icao,
                detected_runway_name,
                tonumber(detected_runway.source_priority) or 0,
                tonumber(detected_runway.spatial_candidate_count) or 0,
                tonumber(detected_runway.exact_candidate_count) or 0,
                RUNWAY_EXACT_CANDIDATE_LIMIT,
                tonumber(detected_runway.distance) or 0.0,
                tostring(detected_runway.source_path or "unknown")
            ))
        else
            detected_airport_icao = ""
            detected_runway_name = ""
            detected_runway_heading_deg = nil
            touchdown_centerline = 0.0
        end

        touchdown_groundspeed_kt = lr_groundspeed_mps * MPS_TO_KT

        if detected_runway_heading_deg ~= nil then
            touchdown_heading_error = normalize_angle_180(
                lr_heading_true - detected_runway_heading_deg
            )
            touchdown_track_error = normalize_angle_180(
                lr_ground_track_true - detected_runway_heading_deg
            )
            touchdown_distance_from_threshold_m =
                calculate_touchdown_distance_from_threshold_m(detected_runway)
        else
            touchdown_heading_error = 0.0
            touchdown_track_error = 0.0
            touchdown_distance_from_threshold_m = 0.0
        end

        bounce_count = 0

        -- Keep the Flare Analysis recorder running through the rollout.
        -- The touchdown marker is stored here, after runway detection, so
        -- lateral deviation samples use the selected runway centerline.
        mark_flare_graph_touchdown(now)

        -- Freeze landing rate on the first contact transition.
        -- Peak G remains sampled every frame for G_CAPTURE_TIME seconds.
        first_touch_time = now
        first_touch_fpm = round(touchdown_candidate_fpm)
        peak_g = lr_g_normal or 0.0
        peak_g_capture_end_time = now + G_CAPTURE_TIME

        armed = false
    end

    if candidate_active and not landing_active then
        if on_ground then
            if (lr_g_normal or 0.0) > peak_g then peak_g = lr_g_normal end

            if (now - candidate_time) >= CONTACT_CONFIRM_TIME then
                landing_active = true
                bounce_airborne_since = nil
            end
        elseif (now - candidate_time) < CONTACT_CONFIRM_TIME then
            candidate_active = false
        end
    end

    if landing_active then
        if peak_g_capture_end_time ~= nil
            and now <= peak_g_capture_end_time
            and (lr_g_normal or 0.0) > peak_g
        then
            peak_g = lr_g_normal
        end

        if not on_ground then
            if bounce_airborne_since == nil then
                bounce_airborne_since = now
            end
        else
            if bounce_airborne_since ~= nil then
                bounce_count = bounce_count + 1
            end
            bounce_airborne_since = nil
        end

        if bounce_airborne_since ~= nil
            and (now - bounce_airborne_since) > BOUNCE_MAX_AIR_TIME
        then
            finalize_result()
            airborne_since = bounce_airborne_since
        elseif peak_g_capture_end_time ~= nil
            and now >= peak_g_capture_end_time
        then
            finalize_result()
        end
    end

    update_post_landing_window_trigger(on_ground, now)

    previous_time = now
    previous_vy = current_vy
    previous_on_ground = on_ground
end

----------------------------------------------------------------------
-- DISPLAY SETTINGS
----------------------------------------------------------------------

local ui = {
    show_realtime_header = true,
    show_total_acceleration = true,
    show_longitudinal_g = true,
    show_lateral_g = true,
    show_vertical_g = true,
    show_max_total_acceleration = true,
    show_thrust = true,
    show_lift = true,
    show_weight = true,
    show_drag = true,
    show_ias = true,
    show_pitch_roll = true,
    show_crab_angle = true,

    show_landing_header = true,
    show_landing_rate = true,
    show_vertical_impact_energy = true,
    show_peak_g = true,
    show_touchdown_pitch_roll = true,
    show_touchdown_ias = true,
    show_touchdown_crab = true,
    show_detected_runway = true,
    show_centerline_offset = true,
    show_wind_components = true,
    show_flare_analysis = true,
    show_alignment = true,
    show_touchdown_distance = true,
    show_groundspeed = true,
    show_bounces = true,
    show_wind_details = true,
    show_landing_score = true,
    show_landing_quality = true,
    show_log_status = true
}

----------------------------------------------------------------------
-- PERSISTENT DISPLAY CONFIGURATION
----------------------------------------------------------------------

-- The file is created automatically in the FlyWithLua Scripts directory.
-- All individual display items default to enabled when no file is present.
DISPLAY_SETTINGS_FILE = "LandingMonitor_UI_Settings.cfg"
DISPLAY_SETTINGS_REVISION = 7

DISPLAY_SETTING_KEYS = {
    "show_realtime_header",
    "show_total_acceleration",
    "show_longitudinal_g",
    "show_lateral_g",
    "show_vertical_g",
    "show_max_total_acceleration",
    "show_thrust",
    "show_lift",
    "show_weight",
    "show_drag",
    "show_ias",
    "show_pitch_roll",
    "show_crab_angle",
    "show_landing_header",
    "show_landing_rate",
    "show_vertical_impact_energy",
    "show_peak_g",
    "show_touchdown_pitch_roll",
    "show_touchdown_ias",
    "show_touchdown_crab",
    "show_detected_runway",
    "show_centerline_offset",
    "show_wind_components",
    "show_flare_analysis",
    "show_alignment",
    "show_touchdown_distance",
    "show_groundspeed",
    "show_bounces",
    "show_wind_details",
    "show_landing_score",
    "show_landing_quality",
    "show_log_status"
}

-- Default behavior preserves the established workflow. The user may disable
-- the automatic parking-brake display from the Settings window; the choice is
-- written to the persistent UI configuration file.
auto_open_post_landing_windows = true
startup_hud_visible = false
startup_landing_summary_visible = false
startup_flare_analysis_visible = false

-- Floating-window operations requested from an ImGui builder are deferred to
-- the next flight-loop frame. This avoids re-entering FlyWithLua's floating-
-- window manager while it is still rendering the Settings window.
WINDOW_ACTION_NONE = 0
WINDOW_ACTION_SHOW = 1
WINDOW_ACTION_HIDE = -1

pending_hud_window_action = WINDOW_ACTION_NONE
pending_landing_window_action = WINDOW_ACTION_NONE
pending_flare_window_action = WINDOW_ACTION_NONE
pending_hud_window_persist = true
pending_landing_window_persist = true
pending_flare_window_persist = true
pending_position_apply = false

function landing_monitor_display_settings_path()
    return (SCRIPT_DIRECTORY or "") .. DISPLAY_SETTINGS_FILE
end

function landing_monitor_config_boolean(value, default_value)
    local normalized = string.lower(tostring(value or ""))

    if normalized == "1" or normalized == "true" or normalized == "yes"
        or normalized == "on"
    then
        return true
    elseif normalized == "0" or normalized == "false" or normalized == "no"
        or normalized == "off"
    then
        return false
    end

    return default_value
end

function save_display_settings()
    local settings_file = io.open(landing_monitor_display_settings_path(), "w")

    if settings_file == nil then
        logMsg("[Landing Monitor] Unable to save UI display settings.")
        return false
    end

    settings_file:write("# Landing Monitor XP12 Version ", LANDING_MONITOR_VERSION, " UI settings\n")
    settings_file:write("# Display-item settings are restored when FlyWithLua reloads the script.\n")
    settings_file:write("# Floating windows always start closed; automatic post-landing opening is separate.\n")
    settings_file:write(
        "settings_revision=",
        tostring(DISPLAY_SETTINGS_REVISION),
        "\n"
    )
    settings_file:write(
        "auto_open_post_landing_windows=",
        auto_open_post_landing_windows and "1" or "0",
        "\n"
    )
    settings_file:write(
        "compact_hud_visible=",
        startup_hud_visible and "1" or "0",
        "\n"
    )
    settings_file:write(
        "landing_summary_visible=",
        startup_landing_summary_visible and "1" or "0",
        "\n"
    )
    settings_file:write(
        "flare_analysis_visible=",
        startup_flare_analysis_visible and "1" or "0",
        "\n"
    )
    settings_file:write(
        "selected_position=",
        tostring(tonumber(selected_position) or POSITION_TOP_LEFT),
        "\n"
    )
    settings_file:write(
        "custom_window_x=",
        tostring(tonumber(custom_window_x) or 40),
        "\n"
    )
    settings_file:write(
        "custom_window_y=",
        tostring(tonumber(custom_window_y) or 300),
        "\n"
    )

    for _, key in ipairs(DISPLAY_SETTING_KEYS) do
        settings_file:write(
            key,
            "=",
            ui[key] and "1" or "0",
            "\n"
        )
    end

    settings_file:close()
    return true
end

function load_display_settings()
    local settings_file = io.open(landing_monitor_display_settings_path(), "r")
    local loaded_settings_revision = 1
    local legacy_analysis_visible = nil
    local landing_visibility_loaded = false
    local flare_visibility_loaded = false

    if settings_file == nil then
        logMsg(
            "[Landing Monitor] UI settings file not found; using all-enabled display defaults."
        )
        return false
    end

    for line in settings_file:lines() do
        local key, value = string.match(
            line,
            "^%s*([%w_]+)%s*=%s*(.-)%s*$"
        )

        if key ~= nil then
            if key == "settings_revision" then
                loaded_settings_revision = tonumber(value) or 1
            elseif key == "auto_open_post_landing_windows" then
                auto_open_post_landing_windows =
                    landing_monitor_config_boolean(
                        value,
                        auto_open_post_landing_windows
                    )
            elseif key == "compact_hud_visible" then
                startup_hud_visible =
                    landing_monitor_config_boolean(value, startup_hud_visible)
            elseif key == "landing_summary_visible" then
                startup_landing_summary_visible =
                    landing_monitor_config_boolean(
                        value,
                        startup_landing_summary_visible
                    )
                landing_visibility_loaded = true
            elseif key == "flare_analysis_visible" then
                startup_flare_analysis_visible =
                    landing_monitor_config_boolean(
                        value,
                        startup_flare_analysis_visible
                    )
                flare_visibility_loaded = true
            elseif key == "analysis_windows_visible" then
                -- Backward compatibility with revisions that stored both
                -- analysis windows under one combined preference.
                legacy_analysis_visible =
                    landing_monitor_config_boolean(value, false)
            elseif key == "selected_position" then
                local position_value = tonumber(value)
                if position_value ~= nil
                    and position_value >= 1
                    and position_value <= 7
                then
                    selected_position = math.floor(position_value)
                end
            elseif key == "custom_window_x" then
                custom_window_x = tonumber(value) or custom_window_x
            elseif key == "custom_window_y" then
                custom_window_y = tonumber(value) or custom_window_y
            elseif ui[key] ~= nil then
                ui[key] = landing_monitor_config_boolean(value, ui[key])
            end
        end
    end

    settings_file:close()

    if legacy_analysis_visible ~= nil then
        if not landing_visibility_loaded then
            startup_landing_summary_visible = legacy_analysis_visible
        end

        if not flare_visibility_loaded then
            startup_flare_analysis_visible = legacy_analysis_visible
        end
    end

    -- Revision 2 changed the first-run/default HUD position from Middle Left
    -- to Top Left. Newer files preserve the user's explicit position.
    if loaded_settings_revision < 2
        and selected_position == POSITION_MIDDLE_LEFT
    then
        selected_position = POSITION_TOP_LEFT
        logMsg(
            "[Landing Monitor] UI settings migrated: default HUD position changed to Top Left."
        )
    end

    -- Revision 7 re-enables automatic post-landing opening once for older
    -- configuration files. This repairs installations where revision 6 had
    -- retained a disabled value while the user expected parking-brake opening.
    -- Any later change made in revision 7 remains persistent.
    if loaded_settings_revision < 7 then
        auto_open_post_landing_windows = true
        logMsg(
            "[Landing Monitor] UI settings migrated to revision 7: automatic post-landing display enabled."
        )
    end

    logMsg("[Landing Monitor] Persistent UI display settings loaded.")
    return true
end

function enable_all_display_items()
    for _, key in ipairs(DISPLAY_SETTING_KEYS) do
        ui[key] = true
    end

    save_display_settings()
end

-- The UI configuration below intentionally uses script-specific global
-- symbols. Lua 5.1 limits a main chunk to 200 active local variables; keeping
-- these non-sensitive UI values global leaves sufficient headroom and prevents
-- FlyWithLua from quarantining the script as features are added.
POSITION_MIDDLE_LEFT = 1
POSITION_TOP_LEFT = 2
POSITION_BOTTOM_LEFT = 3
POSITION_TOP_RIGHT = 4
POSITION_MIDDLE_RIGHT = 5
POSITION_BOTTOM_RIGHT = 6
POSITION_CUSTOM = 7

selected_position = POSITION_TOP_LEFT
custom_window_x = 40
custom_window_y = 300

settings_window = nil

----------------------------------------------------------------------
-- IMGUI WINDOW
----------------------------------------------------------------------

-- Default window dimensions. The window remains user-resizable.
WINDOW_WIDTH = 720
WINDOW_HEIGHT = 720
WINDOW_LEFT_MARGIN = 40

lr_window = nil
lr_window_visible = false
last_screen_width = nil
last_screen_height = nil

function current_screen_width()
    return tonumber(SCREEN_WIDTH) or 1920
end

function current_screen_height()
    -- FlyWithLua historically exposes SCREEN_HIGHT with this spelling.
    return tonumber(SCREEN_HIGHT)
        or tonumber(SCREEN_HEIGHT)
        or 1080
end

function apply_main_window_position(force)
    if lr_window == nil then
        return
    end

    local screen_width = current_screen_width()
    local screen_height = current_screen_height()

    if not force
        and screen_width == last_screen_width
        and screen_height == last_screen_height
    then
        return
    end

    last_screen_width = screen_width
    last_screen_height = screen_height

    local margin = WINDOW_LEFT_MARGIN
    local x = margin
    local y = math.max(0, math.floor((screen_height - WINDOW_HEIGHT) / 2))

    if selected_position == POSITION_TOP_LEFT then
        x = margin
        y = screen_height - WINDOW_HEIGHT - margin
    elseif selected_position == POSITION_BOTTOM_LEFT then
        x = margin
        y = margin
    elseif selected_position == POSITION_TOP_RIGHT then
        x = screen_width - WINDOW_WIDTH - margin
        y = screen_height - WINDOW_HEIGHT - margin
    elseif selected_position == POSITION_MIDDLE_RIGHT then
        x = screen_width - WINDOW_WIDTH - margin
        y = math.floor((screen_height - WINDOW_HEIGHT) / 2)
    elseif selected_position == POSITION_BOTTOM_RIGHT then
        x = screen_width - WINDOW_WIDTH - margin
        y = margin
    elseif selected_position == POSITION_CUSTOM then
        x = custom_window_x
        y = custom_window_y
    end

    x = math.max(0, math.min(x, screen_width - WINDOW_WIDTH))
    y = math.max(0, math.min(y, screen_height - WINDOW_HEIGHT))

    float_wnd_set_position(lr_window, x, y)
end

function lr_draw_realtime_data()
    if ui.show_realtime_header then
        imgui.TextUnformatted("REAL-TIME DATA")
        imgui.Separator()
    end

    if ui.show_total_acceleration then
        imgui.TextUnformatted(string.format(
            "Total Acceleration : %.2f g",
            tonumber(total_acceleration_g) or 0.0
        ))
    end

    if ui.show_max_total_acceleration then
        imgui.TextUnformatted(
            flight_max_total_g ~= nil
                and string.format(
                    "Maximum Total Acceleration : %.2f g",
                    tonumber(flight_max_total_g) or 0.0
                )
                or "Maximum Total Acceleration : --"
        )
    end

    if ui.show_longitudinal_g then
        imgui.TextUnformatted(string.format(
            "Longitudinal G : %.2f g",
            tonumber(filtered_axial_g) or 0.0
        ))
    end

    if ui.show_lateral_g then
        imgui.TextUnformatted(string.format(
            "Lateral G : %.2f g",
            tonumber(filtered_side_g) or 0.0
        ))
    end

    if ui.show_vertical_g then
        imgui.TextUnformatted(string.format(
            "Vertical G : %.2f g",
            tonumber(filtered_vertical_g) or 0.0
        ))
    end

    local tas_kt = (tonumber(lr_tas_mps) or 0.0) * MPS_TO_KT
    local gs_kt = (tonumber(lr_groundspeed_mps) or 0.0) * MPS_TO_KT
    local aircraft_is_on_ground =
        (tonumber(lr_on_ground) or 0.0) ~= 0.0
    local real_time_angles_available =
        not (
            aircraft_is_on_ground
            and gs_kt < HUD_GROUND_ANGLE_MIN_GROUNDSPEED_KT
        )

    if ui.show_ias then
        imgui.TextUnformatted(string.format(
            "IAS / TAS / GS : %.0f / %.0f / %.0f kt",
            tonumber(lr_ias) or 0.0,
            tas_kt,
            gs_kt
        ))
    end

    if ui.show_pitch_roll then
        imgui.TextUnformatted(string.format(
            "Pitch / Roll : %.1f / %.1f deg",
            tonumber(lr_pitch) or 0.0,
            tonumber(lr_roll) or 0.0
        ))
        imgui.TextUnformatted(
            real_time_angles_available
                and string.format(
                    "Angle of Attack : %.1f deg",
                    tonumber(lr_aoa_deg) or 0.0
                )
                or "Angle of Attack : --"
        )
    end

    if ui.show_crab_angle then
        imgui.TextUnformatted(
            real_time_angles_available
                and string.format(
                    "Crab Angle : %.1f deg",
                    calculate_crab_angle()
                )
                or "Crab Angle : --"
        )
    end

    local thrust_kn = trajectory_displayed_thrust_kn
    local drag_kn = trajectory_displayed_drag_kn
    local lift_kn = trajectory_displayed_lift_kn
    local weight_kn =
        math.max(0.0, tonumber(aircraft_total_mass_kg) or 0.0)
        * STANDARD_GRAVITY_MPS2 / 1000.0

    if ui.show_thrust then
        imgui.TextUnformatted(string.format(
            "Thrust : %.1f kN",
            thrust_kn
        ))
    end

    if ui.show_drag then
        imgui.TextUnformatted(string.format(
            "Drag : %.1f kN",
            drag_kn
        ))
    end

    if ui.show_lift then
        imgui.TextUnformatted(string.format(
            "Lift : %.1f kN",
            lift_kn
        ))
    end

    if ui.show_weight then
        imgui.TextUnformatted(string.format(
            "Weight : %.1f kN",
            weight_kn
        ))
    end

    if ui.show_lift and ui.show_weight and weight_kn > 0.001 then
        imgui.TextUnformatted(string.format(
            "Lift / Weight : %.3f",
            lift_kn / weight_kn
        ))
    end

    if ui.show_thrust and ui.show_drag and drag_kn > 0.001 then
        imgui.TextUnformatted(string.format(
            "Thrust / Drag : %.3f",
            thrust_kn / drag_kn
        ))
    end

    if armed then
        imgui.TextUnformatted("Landing monitor : ARMED")
    elseif landing_active or candidate_active then
        imgui.TextUnformatted("Landing monitor : TOUCHDOWN CAPTURE")
    else
        imgui.TextUnformatted("Landing monitor : waiting for flight")
    end
end

function lr_draw_last_landing()
    imgui.Spacing()

    if ui.show_landing_header then
        imgui.TextUnformatted("LAST LANDING")
        imgui.Separator()
    end

    if not result_ready then
        imgui.TextUnformatted("No landing recorded since loading.")
        return
    end

    if ui.show_landing_rate then
        imgui.TextUnformatted(string.format(
            "Landing Rate : %d ft/min",
            tonumber(result_fpm) or 0
        ))
    end

    if ui.show_peak_g then
        imgui.TextUnformatted(string.format(
            "Peak G : %.2f g",
            tonumber(result_g) or 0.0
        ))
    end

    if ui.show_vertical_impact_energy then
        imgui.TextUnformatted(string.format(
            "Vertical Impact Energy : %.1f kJ",
            tonumber(result_vertical_impact_energy_kj) or 0.0
        ))
    end

    if ui.show_touchdown_ias then
        imgui.TextUnformatted(string.format(
            "Touchdown IAS : %.0f kt",
            tonumber(result_ias) or 0.0
        ))
    end

    if ui.show_touchdown_pitch_roll then
        imgui.TextUnformatted(string.format(
            "Touchdown Pitch / Roll / AoA : %.1f / %.1f / %.1f deg",
            tonumber(result_pitch) or 0.0,
            tonumber(result_roll) or 0.0,
            tonumber(result_aoa) or 0.0
        ))
    end

    if ui.show_touchdown_crab then
        imgui.TextUnformatted(string.format(
            "Touchdown Crab Angle : %.1f deg",
            tonumber(result_crab) or 0.0
        ))
    end

    if ui.show_detected_runway then
        if result_runway_detected then
            imgui.TextUnformatted(string.format(
                "Runway : %s RWY %s",
                tostring(result_airport_icao or ""),
                tostring(result_runway_name or "")
            ))
        else
            imgui.TextUnformatted("Runway : not detected")
        end
    end

    if ui.show_centerline_offset then
        if result_runway_detected then
            local centerline_m = tonumber(result_centerline) or 0.0
            imgui.TextUnformatted(string.format(
                "Centerline Offset : %.1f m / %.1f ft",
                centerline_m,
                centerline_m * M_TO_FT
            ))
        else
            imgui.TextUnformatted("Centerline Offset : unavailable")
        end
    end

    if ui.show_touchdown_distance then
        if result_runway_detected then
            local touchdown_distance_m =
                tonumber(result_touchdown_distance_m) or 0.0
            imgui.TextUnformatted(string.format(
                "Threshold -> Touchdown : %.0f m / %.0f ft",
                touchdown_distance_m,
                touchdown_distance_m * M_TO_FT
            ))
        else
            imgui.TextUnformatted("Threshold -> Touchdown : unavailable")
        end
    end

    if ui.show_groundspeed then
        imgui.TextUnformatted(string.format(
            "Touchdown Ground Speed : %.1f kt",
            tonumber(result_groundspeed_kt) or 0.0
        ))
    end

    if ui.show_alignment then
        if result_runway_detected then
            imgui.TextUnformatted(string.format(
                "Heading / Track Error : %.1f / %.1f deg",
                tonumber(result_heading_error) or 0.0,
                tonumber(result_track_error) or 0.0
            ))
        else
            imgui.TextUnformatted("Heading / Track Error : unavailable")
        end
    end

    if ui.show_wind_components then
        if result_runway_detected then
            imgui.TextUnformatted(string.format(
                "Headwind / Crosswind : %.1f / %.1f kt",
                tonumber(result_headwind) or 0.0,
                tonumber(result_crosswind) or 0.0
            ))
        else
            imgui.TextUnformatted("Headwind / Crosswind : unavailable")
        end
    end

    if ui.show_flare_analysis then
        if result_preflare_detected then
            local preflare_height_m =
                tonumber(result_preflare_height_m) or 0.0
            imgui.TextUnformatted(string.format(
                "Pre-Flare Height : %.1f m / %.1f ft",
                preflare_height_m,
                preflare_height_m * M_TO_FT
            ))
            imgui.TextUnformatted(string.format(
                "Pre-Flare -> Flare : %.2f s | Peak Joystick %.1f %%",
                tonumber(result_preflare_lead_time_s) or 0.0,
                tonumber(result_preflare_peak_joystick_percent) or 0.0
            ))
        else
            imgui.TextUnformatted("Pre-Flare : not detected")
        end

        local flare_height_m = tonumber(result_flare_height_m) or 0.0
        imgui.TextUnformatted(string.format(
            "Flare Height : %.1f m / %.1f ft",
            flare_height_m,
            flare_height_m * M_TO_FT
        ))

        imgui.TextUnformatted(string.format(
            "Flare Duration : %.1f s",
            tonumber(result_flare_duration_s) or 0.0
        ))

        local flare_distance_display_m =
            tonumber(result_flare_distance_m) or 0.0
        imgui.TextUnformatted(string.format(
            "Flare Start -> Touchdown : %.0f m / %.0f ft",
            flare_distance_display_m,
            flare_distance_display_m * M_TO_FT
        ))

        local score_start_label =
            result_score_distance_start_mode == "MID_PRE-FLARE_FLARE"
                and "midpoint PRE-FLARE / FLARE"
                or "FLARE"
        imgui.TextUnformatted(string.format(
            "Score Distance Start : %s at %.1f m / %.1f ft RA",
            score_start_label,
            tonumber(result_score_distance_start_agl_m) or 0.0,
            (tonumber(result_score_distance_start_agl_m) or 0.0) * M_TO_FT
        ))
        imgui.TextUnformatted(string.format(
            "Score Distance -> Touchdown : %.0f m / %.0f ft",
            tonumber(result_score_flare_distance_m) or 0.0,
            (tonumber(result_score_flare_distance_m) or 0.0) * M_TO_FT
        ))

        if result_runway_detected then
            local flare_to_threshold_m =
                flare_distance_display_m
                - (tonumber(result_touchdown_distance_m) or 0.0)

            if flare_to_threshold_m >= 0.0 then
                imgui.TextUnformatted(string.format(
                    "Flare Start -> Threshold : %.0f m / %.0f ft before threshold",
                    flare_to_threshold_m,
                    flare_to_threshold_m * M_TO_FT
                ))
            else
                local flare_after_threshold_m =
                    math.abs(flare_to_threshold_m)
                imgui.TextUnformatted(string.format(
                    "Flare Start -> Threshold : %.0f m / %.0f ft after threshold",
                    flare_after_threshold_m,
                    flare_after_threshold_m * M_TO_FT
                ))
            end
        end
    end

    if ui.show_bounces then
        imgui.TextUnformatted(string.format(
            "Bounce Count : %d",
            tonumber(result_bounce_count) or 0
        ))
    end

    if ui.show_wind_details then
        imgui.TextUnformatted(string.format(
            "Wind : %.1f kt from %.0f deg | Maximum last 30 s : %.1f kt",
            tonumber(result_wind_speed_kt) or 0.0,
            tonumber(result_wind_direction_deg) or 0.0,
            tonumber(result_max_wind_30s_kt) or 0.0
        ))
    end

    if ui.show_landing_score then
        imgui.TextUnformatted(string.format(
            "Landing Score : %d / 100",
            tonumber(result_landing_score) or 0
        ))
    end

    if ui.show_landing_quality then
        imgui.TextUnformatted(
            string.format(
                "Landing Quality : %s (Peak G %.2f g)",
                classify_landing(result_g),
                tonumber(result_g) or 0.0
            )
        )
    end

    if ui.show_log_status then
        imgui.TextUnformatted(
            "CSV Log : automatic | separator " .. csv_separator_label()
        )
    end
end

function lr_window_build(window, x, y)
    imgui.TextUnformatted(
        "Landing Monitor XP12 - Version " .. LANDING_MONITOR_VERSION
    )
    imgui.Separator()
    lr_draw_realtime_data()
    lr_draw_last_landing()
end

function lr_window_closed(window)
    lr_window = nil
    lr_window_visible = false
    startup_landing_summary_visible = false
    save_display_settings()
end

function lr_create_window()
    if lr_window ~= nil then
        lr_window_visible = true
        return false
    end

    -- Window creation is called only from the deferred flight-loop handler,
    -- never directly from an active ImGui builder callback.
    local created, new_window = pcall(
        float_wnd_create,
        WINDOW_WIDTH,
        WINDOW_HEIGHT,
        1,
        true
    )

    if not created or new_window == nil then
        logMsg("[Landing Monitor] Unable to create touchdown-score window.")
        lr_window = nil
        lr_window_visible = false
        return false
    end

    lr_window = new_window
    pcall(
        float_wnd_set_title,
        lr_window,
        "Landing Monitor XP12 - " .. LANDING_MONITOR_VERSION
    )
    pcall(float_wnd_set_imgui_builder, lr_window, "lr_window_build")
    pcall(float_wnd_set_onclose, lr_window, "lr_window_closed")

    -- Resolution-independent window placement.
    apply_main_window_position(true)
    lr_window_visible = true
    logMsg("[Landing Monitor] Touchdown-score window created.")
    return true
end

REALTIME_OPTIONS = {
    {"show_realtime_header", "Show Real-Time Data header"},
    {"show_total_acceleration", "Show Total Acceleration"},
    {"show_longitudinal_g", "Show Longitudinal G"},
    {"show_lateral_g", "Show Lateral G"},
    {"show_vertical_g", "Show Vertical G"},
    {"show_max_total_acceleration", "Show Max Total Acceleration"},
    {"show_thrust", "Show Thrust"},
    {"show_lift", "Show Lift"},
    {"show_weight", "Show Weight"},
    {"show_drag", "Show Drag"},
    {"show_ias", "Show IAS"},
    {"show_pitch_roll", "Show Pitch / Roll"},
    {"show_crab_angle", "Show Crab Angle"}
}

LANDING_OPTIONS = {
    {"show_landing_header", "Show Last Landing header"},
    {"show_landing_rate", "Show Landing Rate"},
    {"show_vertical_impact_energy", "Show Vertical Impact Energy"},
    {"show_peak_g", "Show Peak G"},
    {"show_touchdown_pitch_roll", "Show Touchdown Pitch / Roll"},
    {"show_touchdown_ias", "Show Touchdown IAS"},
    {"show_touchdown_crab", "Show Touchdown Crab Angle"},
    {"show_detected_runway", "Show Detected Runway"},
    {"show_centerline_offset", "Show Centerline Offset"},
    {"show_wind_components", "Show Wind Components"},
    {"show_groundspeed", "Show Touchdown Ground Speed"},
    {"show_alignment", "Show Runway Alignment"},
    {"show_touchdown_distance", "Show Touchdown Distance"},
    {"show_flare_analysis", "Show Flare Analysis"},
    {"show_bounces", "Show Bounce Count"},
    {"show_wind_details", "Show Wind Details"},
    {"show_landing_score", "Show Landing Score"},
    {"show_landing_quality", "Show Landing Quality"},
    {"show_log_status", "Show CSV Log Status"}
}

POSITION_BUTTONS = {
    {"Top Left", POSITION_TOP_LEFT},
    {"Middle Left", POSITION_MIDDLE_LEFT},
    {"Bottom Left", POSITION_BOTTOM_LEFT},
    {"Top Right", POSITION_TOP_RIGHT},
    {"Middle Right", POSITION_MIDDLE_RIGHT},
    {"Bottom Right", POSITION_BOTTOM_RIGHT}
}

function draw_checkbox_group(title, options)
    imgui.Spacing()
    imgui.TextUnformatted(title)
    imgui.Separator()

    for _, option in ipairs(options) do
        local key = option[1]
        local label = option[2]
        local changed
        changed, ui[key] = imgui.Checkbox(label, ui[key])

        if changed then
            save_display_settings()
        end
    end
end

function lr_settings_build(window, x, y)
    imgui.TextUnformatted("DISPLAY PRESET")
    imgui.Separator()

    if imgui.Button("Enable All Display Items") then
        enable_all_display_items()
    end

    imgui.TextUnformatted(
        "All real-time and landing display items are enabled by default."
    )

    draw_checkbox_group("REAL-TIME DATA", REALTIME_OPTIONS)
    draw_checkbox_group("LANDING DATA", LANDING_OPTIONS)

    imgui.Spacing()
    imgui.TextUnformatted("WINDOW VISIBILITY")
    imgui.Separator()

    local hud_toggle_label =
        lr_hud_window_visible
            and "Hide Compact Real-Time HUD"
            or "Show Compact Real-Time HUD"

    if imgui.Button(hud_toggle_label) then
        lr_request_toggle_hud_window()
    end

    local landing_toggle_label =
        lr_window_visible
            and "Hide Landing Monitor (Touchdown Score)"
            or "Show Landing Monitor (Touchdown Score)"

    if imgui.Button(landing_toggle_label) then
        lr_request_toggle_landing_summary_window()
    end

    local flare_toggle_label =
        flare_graph_window_visible
            and "Hide Flare & Rollout Analysis"
            or "Show Flare & Rollout Analysis"

    if imgui.Button(flare_toggle_label) then
        lr_request_toggle_flare_analysis_window()
    end

    imgui.Spacing()
    imgui.TextUnformatted("AUTOMATIC POST-LANDING DISPLAY")
    imgui.Separator()

    local auto_open_changed
    auto_open_changed, auto_open_post_landing_windows = imgui.Checkbox(
        "Open Landing Monitor + Flare Analysis when parking brake is applied",
        auto_open_post_landing_windows
    )

    if auto_open_changed then
        save_display_settings()
    end

    imgui.TextUnformatted(
        "When disabled, recording and CSV export continue normally; each window remains available from its independent toggle."
    )
    imgui.TextUnformatted(
        "Display choices are saved in " .. DISPLAY_SETTINGS_FILE
    )

    imgui.Spacing()
    imgui.TextUnformatted("CSV SETTINGS")
    imgui.Separator()
    imgui.TextUnformatted("Separator: " .. csv_separator_label())

    if imgui.Button("Comma (,)") then
        select_csv_separator(CSV_SEPARATOR_COMMA)
    end

    imgui.SameLine()

    if imgui.Button("Semicolon (;)") then
        select_csv_separator(CSV_SEPARATOR_SEMICOLON)
    end

    imgui.SameLine()

    if imgui.Button("Tab") then
        select_csv_separator(CSV_SEPARATOR_TAB)
    end

    imgui.Spacing()
    imgui.TextUnformatted("RUNWAY DATABASE")
    imgui.Separator()
    imgui.TextUnformatted(runway_database_status)

    if imgui.Button("Rebuild Runway Database") then
        rebuild_runway_database()
    end

    imgui.Spacing()
    imgui.TextUnformatted("WINDOW POSITION")
    imgui.Separator()

    for index, item in ipairs(POSITION_BUTTONS) do
        if index > 1 and (index - 1) % 3 ~= 0 then
            imgui.SameLine()
        end

        if imgui.Button(item[1]) then
            selected_position = item[2]
            lr_request_apply_selected_position()
        end
    end

    if imgui.Button("Use Custom Position") then
        selected_position = POSITION_CUSTOM
        lr_request_apply_selected_position()
    end

    if selected_position == POSITION_CUSTOM then
        local x_changed
        local y_changed

        x_changed, custom_window_x =
            imgui.InputInt("Custom X", custom_window_x)
        y_changed, custom_window_y =
            imgui.InputInt("Custom Y", custom_window_y)

        if x_changed or y_changed then
            lr_request_apply_selected_position()
        end
    end

    if imgui.Button("Apply Position") then
        lr_request_apply_selected_position()
    end

    imgui.SameLine()

    if imgui.Button("Reset to Top Left") then
        selected_position = POSITION_TOP_LEFT
        lr_request_apply_selected_position()
    end
end

function lr_settings_closed(window)
    settings_window = nil
end

function lr_create_settings_window()
    if settings_window ~= nil then
        return
    end

    settings_window = float_wnd_create(
        520,
        900,
        1,
        true
    )

    float_wnd_set_title(
        settings_window,
        "Landing Monitor Settings"
    )

    float_wnd_set_imgui_builder(
        settings_window,
        "lr_settings_build"
    )

    float_wnd_set_onclose(
        settings_window,
        "lr_settings_closed"
    )

    -- No explicit position here. Let X-Plane/FlyWithLua place the
    -- Settings window safely. The previous code passed lr_hud_window
    -- (nil at this point) to float_wnd_set_position and could crash FWL.
end


----------------------------------------------------------------------
-- COMPACT IMGUI HUD
----------------------------------------------------------------------

lr_hud_window = nil
lr_hud_window_visible = false
lr_hud_builder_logged = false
LR_HUD_WIDTH = 700
LR_HUD_HEIGHT = 120
LR_HUD_X = 15
-- Safe logical-screen coordinate for 1440p/2160p and Windows UI scaling.
LR_HUD_Y = 1280

-- Applies the selected position to the compact HUD and, when open,
-- to the large Landing Monitor display. The settings buttons previously
-- moved only the large display, so they appeared to do nothing when that
-- window was closed.
function lr_apply_selected_position()
    local physical_width = current_screen_width()
    local physical_height = current_screen_height()

    -- On some Windows/4K configurations FlyWithLua reports physical pixels
    -- while floating windows use scaled logical coordinates. Normalize a
    -- display taller than 1440 px to a 1440-px logical workspace.
    local coordinate_scale = 1.0
    if physical_height > 1440 then
        coordinate_scale = 1440.0 / physical_height
    end

    local screen_width = math.floor(physical_width * coordinate_scale)
    local screen_height = math.floor(physical_height * coordinate_scale)
    local margin = 15
    local x = margin
    local y = math.max(margin, math.floor((screen_height - LR_HUD_HEIGHT) / 2))

    if selected_position == POSITION_TOP_LEFT then
        x = margin
        y = screen_height - LR_HUD_HEIGHT - margin
    elseif selected_position == POSITION_BOTTOM_LEFT then
        x = margin
        y = margin
    elseif selected_position == POSITION_TOP_RIGHT then
        x = screen_width - LR_HUD_WIDTH - margin
        y = screen_height - LR_HUD_HEIGHT - margin
    elseif selected_position == POSITION_MIDDLE_RIGHT then
        x = screen_width - LR_HUD_WIDTH - margin
        y = math.floor((screen_height - LR_HUD_HEIGHT) / 2)
    elseif selected_position == POSITION_BOTTOM_RIGHT then
        x = screen_width - LR_HUD_WIDTH - margin
        y = margin
    elseif selected_position == POSITION_CUSTOM then
        x = custom_window_x
        y = custom_window_y
    end

    x = math.max(0, math.min(x, math.max(0, screen_width - LR_HUD_WIDTH)))
    y = math.max(0, math.min(y, math.max(0, screen_height - LR_HUD_HEIGHT)))

    LR_HUD_X = x
    LR_HUD_Y = y

    if lr_hud_window ~= nil then
        pcall(float_wnd_set_position, lr_hud_window, LR_HUD_X, LR_HUD_Y)
    end

    -- Keep the decorated display synchronized when it is open. This function
    -- is executed only from the deferred flight-loop handler, never directly
    -- from the Settings ImGui builder.
    apply_main_window_position(true)
    save_display_settings()
end

function lr_request_apply_selected_position()
    pending_position_apply = true
end

function lr_hud_status()
    if landing_active or candidate_active then
        return "CAPTURE"
    elseif armed then
        return "ARMED"
    end

    return "WAITING"
end

function lr_hud_draw_light_background()
    -- Draw a light neutral panel behind the compact HUD content.
    -- FlyWithLua builds may expose ImGui draw-list functions with slightly
    -- different calling conventions, so several safe variants are tried.
    -- The function returns true only when the light panel was actually drawn.
    if imgui.GetWindowDrawList == nil
        or imgui.GetWindowPos == nil
        or imgui.GetWindowSize == nil
    then
        return false
    end

    local position_ok, window_x, window_y = pcall(imgui.GetWindowPos)
    local size_ok, window_width, window_height = pcall(imgui.GetWindowSize)
    local draw_list = imgui.GetWindowDrawList()

    if not position_ok or not size_ok or draw_list == nil then
        return false
    end

    window_x = tonumber(window_x)
    window_y = tonumber(window_y)
    window_width = tonumber(window_width)
    window_height = tonumber(window_height)

    if window_x == nil or window_y == nil
        or window_width == nil or window_height == nil
    then
        return false
    end

    local background_colour = 0xFFF0F0F0
    local border_colour = 0xFF606060
    local x2 = window_x + window_width
    local y2 = window_y + window_height
    local filled = false

    -- Scalar-coordinate form used by several FlyWithLua NG+ builds.
    filled = pcall(function()
        draw_list:AddRectFilled(
            window_x,
            window_y,
            x2,
            y2,
            background_colour,
            3.0
        )
    end)

    -- Namespace-function form used by some ImGui bindings.
    if not filled and imgui.AddRectFilled ~= nil then
        filled = pcall(
            imgui.AddRectFilled,
            draw_list,
            window_x,
            window_y,
            x2,
            y2,
            background_colour,
            3.0
        )
    end

    -- Vector/table form used by newer sol2 ImGui bindings.
    if not filled then
        filled = pcall(function()
            draw_list:AddRectFilled(
                { x = window_x, y = window_y },
                { x = x2, y = y2 },
                background_colour,
                3.0
            )
        end)
    end

    if filled then
        pcall(function()
            draw_list:AddRect(
                window_x,
                window_y,
                x2,
                y2,
                border_colour,
                3.0,
                0,
                1.0
            )
        end)
    end

    return filled
end

function lr_hud_push_dark_text(light_background_drawn)
    -- Never switch to dark text unless the light panel was successfully
    -- rendered. This prevents nearly invisible black text on a dark window
    -- if a particular FlyWithLua ImGui build rejects the draw-list call.
    if not light_background_drawn
        or imgui.PushStyleColor == nil
        or imgui.constant == nil
        or imgui.constant.Col == nil
        or imgui.constant.Col.Text == nil
    then
        return false
    end

    return pcall(
        imgui.PushStyleColor,
        imgui.constant.Col.Text,
        0xFF202020
    )
end

function lr_hud_pop_dark_text(was_pushed)
    if was_pushed and imgui.PopStyleColor ~= nil then
        pcall(imgui.PopStyleColor, 1)
    end
end

function lr_hud_build(window, x, y)
    if not lr_hud_builder_logged then
        logMsg("[Landing Monitor] Overlay HUD builder is running.")
        lr_hud_builder_logged = true
    end

    local light_background_drawn = lr_hud_draw_light_background()
    local dark_text_pushed = lr_hud_push_dark_text(light_background_drawn)

    local function add_part(parts, enabled, value)
        if enabled then
            table.insert(parts, value)
        end
    end

    local function draw_parts(parts)
        if #parts > 0 then
            imgui.TextUnformatted(table.concat(parts, "   "))
        end
    end

    -- The script version is always visible in the Compact Real-Time Data HUD.
    imgui.TextUnformatted(
        "LANDING MONITOR XP12 " .. LANDING_MONITOR_VERSION
    )
    imgui.SameLine()
    imgui.TextUnformatted("  |  " .. lr_hud_status())

    if ui.show_realtime_header then
        imgui.Separator()
    end

    -- LINE 1: acceleration values.
    local line1 = {}

    add_part(
        line1,
        ui.show_total_acceleration,
        string.format("GTOT %.2f", tonumber(total_acceleration_g) or 0.0)
    )
    add_part(
        line1,
        ui.show_max_total_acceleration,
        flight_max_total_g ~= nil
            and string.format("MAX GTOT %.2f", tonumber(flight_max_total_g) or 0.0)
            or "MAX GTOT --"
    )
    add_part(
        line1,
        ui.show_longitudinal_g,
        string.format("GX %.2f", tonumber(filtered_axial_g) or 0.0)
    )
    add_part(
        line1,
        ui.show_lateral_g,
        string.format("GY %.2f", tonumber(filtered_side_g) or 0.0)
    )
    add_part(
        line1,
        ui.show_vertical_g,
        string.format("GZ %.2f", tonumber(filtered_vertical_g) or 0.0)
    )

    draw_parts(line1)

    -- LINE 2: speeds, attitude, crab angle and angle of attack.
    local line2 = {}
    local tas_kt = (tonumber(lr_tas_mps) or 0.0) * MPS_TO_KT
    local gs_kt = (tonumber(lr_groundspeed_mps) or 0.0) * MPS_TO_KT
    local aircraft_is_on_ground =
        (tonumber(lr_on_ground) or 0.0) ~= 0.0
    local real_time_angles_available =
        not (
            aircraft_is_on_ground
            and gs_kt < HUD_GROUND_ANGLE_MIN_GROUNDSPEED_KT
        )

    if ui.show_ias then
        table.insert(
            line2,
            string.format(
                "IAS %.0f kt   TAS %.0f kt   GS %.0f kt",
                tonumber(lr_ias) or 0.0,
                tas_kt,
                gs_kt
            )
        )
    end
    add_part(
        line2,
        ui.show_pitch_roll,
        string.format(
            "PITCH %.1f deg   ROLL %.1f deg",
            tonumber(lr_pitch) or 0.0,
            tonumber(lr_roll) or 0.0
        )
    )
    add_part(
        line2,
        ui.show_crab_angle,
        real_time_angles_available
            and string.format(
                "CRAB %.1f deg",
                tonumber(calculate_crab_angle()) or 0.0
            )
            or "CRAB --"
    )
    add_part(
        line2,
        ui.show_pitch_roll,
        real_time_angles_available
            and string.format(
                "AOA %.1f deg",
                tonumber(lr_aoa_deg) or 0.0
            )
            or "AOA --"
    )

    draw_parts(line2)

    -- LINE 3: aerodynamic forces and ratios.
    local line3 = {}
    -- Lift and Drag are resolved directly in the flight-path reference frame.
    -- Thrust is projected onto that same axis. The three displayed values use
    -- identical filtering and are refreshed together at 5 Hz.
    local thrust_kn = trajectory_displayed_thrust_kn
    local drag_kn = trajectory_displayed_drag_kn
    local lift_kn = trajectory_displayed_lift_kn
    local weight_kn =
        math.max(0.0, tonumber(aircraft_total_mass_kg) or 0.0)
        * STANDARD_GRAVITY_MPS2 / 1000.0

    add_part(
        line3,
        ui.show_thrust,
        string.format("THRUST %.1f kN", thrust_kn)
    )
    add_part(
        line3,
        ui.show_drag,
        string.format("DRAG %.1f kN", drag_kn)
    )
    add_part(
        line3,
        ui.show_lift,
        string.format("LIFT %.1f kN", lift_kn)
    )
    add_part(
        line3,
        ui.show_weight,
        string.format("WEIGHT %.1f kN", weight_kn)
    )

    if ui.show_lift and ui.show_weight and weight_kn > 0.001 then
        table.insert(
            line3,
            string.format("L/W %.3f", lift_kn / weight_kn)
        )
    end

    if ui.show_thrust and ui.show_drag and drag_kn > 0.001 then
        table.insert(
            line3,
            string.format("T/D %.3f", thrust_kn / drag_kn)
        )
    end

    draw_parts(line3)

    -- LINE 4: touchdown and flare summary.
    local line4 = {}

    if result_ready then
        add_part(
            line4,
            ui.show_landing_rate,
            string.format("VS %d fpm", tonumber(result_fpm) or 0)
        )
        add_part(
            line4,
            ui.show_peak_g,
            string.format("PEAK %.2f g", tonumber(result_g) or 0.0)
        )
        add_part(
            line4,
            ui.show_touchdown_distance,
            result_runway_detected
                and string.format("TD %.0f m", tonumber(result_touchdown_distance_m) or 0.0)
                or "TD --"
        )
        add_part(
            line4,
            ui.show_flare_analysis,
            string.format("FLARE %.0f m", tonumber(result_flare_distance_m) or 0.0)
        )
        add_part(
            line4,
            ui.show_touchdown_pitch_roll,
            string.format(
                "PITCH %.1f deg   ROLL %.1f deg",
                tonumber(result_pitch) or 0.0,
                tonumber(result_roll) or 0.0
            )
        )
        add_part(
            line4,
            ui.show_touchdown_pitch_roll,
            string.format("AOA %.1f deg", tonumber(result_aoa) or 0.0)
        )
        add_part(
            line4,
            ui.show_centerline_offset,
            result_runway_detected
                and string.format("CTR %.1f m", tonumber(result_centerline) or 0.0)
                or "CTR --"
        )
    else
        add_part(line4, ui.show_landing_rate, "VS -- fpm")
        add_part(line4, ui.show_peak_g, "PEAK --")
        add_part(line4, ui.show_touchdown_distance, "TD --")
        add_part(line4, ui.show_flare_analysis, "FLARE --")
        add_part(
            line4,
            ui.show_touchdown_pitch_roll,
            "PITCH --   ROLL --   AOA --"
        )
        add_part(line4, ui.show_centerline_offset, "CTR --")
    end

    draw_parts(line4)
    lr_hud_pop_dark_text(dark_text_pushed)
end

function lr_hud_closed(window)
    lr_hud_window = nil
    lr_hud_window_visible = false
    startup_hud_visible = false
    save_display_settings()
end

function lr_create_hud_window()
    if lr_hud_window ~= nil then
        lr_hud_window_visible = true
        return false
    end

    local created, new_window = pcall(
        float_wnd_create,
        LR_HUD_WIDTH,
        LR_HUD_HEIGHT,
        0,
        true
    )

    if not created or new_window == nil then
        logMsg("[Landing Monitor] Unable to create compact Real-Time HUD.")
        lr_hud_window = nil
        lr_hud_window_visible = false
        return false
    end

    lr_hud_window = new_window
    pcall(float_wnd_set_imgui_builder, lr_hud_window, "lr_hud_build")
    pcall(float_wnd_set_onclose, lr_hud_window, "lr_hud_closed")

    -- Compact light overlay in a safe visible top-left area.
    pcall(float_wnd_set_position, lr_hud_window, LR_HUD_X, LR_HUD_Y)

    lr_hud_window_visible = true
    logMsg("[Landing Monitor] Compact ImGui HUD created.")
    return true
end

function lr_show_hud_window(persist_preference)
    lr_create_hud_window()
    lr_hud_window_visible = (lr_hud_window ~= nil)

    if lr_hud_window ~= nil then
        lr_apply_selected_position()
    end

    if persist_preference ~= false then
        startup_hud_visible = lr_hud_window_visible
        save_display_settings()
    end
end

function lr_hide_hud_window(persist_preference)
    if lr_hud_window ~= nil then
        local window_to_destroy = lr_hud_window
        lr_hud_window = nil
        lr_hud_window_visible = false
        landing_monitor_destroy_window(window_to_destroy)
    else
        lr_hud_window_visible = false
    end

    if persist_preference ~= false then
        startup_hud_visible = false
        save_display_settings()
    end
end


----------------------------------------------------------------------
-- MANUAL FLARE ANALYSIS WINDOW
----------------------------------------------------------------------

FLARE_GRAPH_WINDOW_WIDTH = 1120
FLARE_GRAPH_WINDOW_HEIGHT = 920

-- Flare Analysis colours use Dear ImGui's packed ABGR format.
-- Each parameter title, scale text and curve share the same colour.
FLARE_COLOUR_VERTICAL_SPEED = 0xFF50E650
FLARE_COLOUR_YOKE = 0xFF00A5FF
FLARE_COLOUR_PITCH = 0xFFFFD050
FLARE_COLOUR_LATERAL_DEVIATION = 0xFFFF80D0
FLARE_COLOUR_RADIO_ALTITUDE = 0xFF40E8FF
PREFLARE_COLOUR_MARKER = 0xFF00FFFF
FLARE_COLOUR_MARKER = 0xFF40FF40
TOUCHDOWN_COLOUR_MARKER = 0xFF4040FF

function graph_min_max(values, default_min, default_max, padding)
    if #values == 0 then
        return default_min, default_max
    end

    local minimum = values[1]
    local maximum = values[1]

    for index = 2, #values do
        local value = values[index]
        if value < minimum then minimum = value end
        if value > maximum then maximum = value end
    end

    if math.abs(maximum - minimum) < 0.001 then
        minimum = minimum - 1.0
        maximum = maximum + 1.0
    end

    local range_padding = (maximum - minimum) * (padding or 0.08)
    return minimum - range_padding, maximum + range_padding
end

function flare_imgui_vec2(value_one, value_two)
    -- FlyWithLua ImGui builds may return screen coordinates either as two
    -- numeric values or as a vector/table object. Normalize both forms.
    if tonumber(value_one) ~= nil and tonumber(value_two) ~= nil then
        return tonumber(value_one), tonumber(value_two)
    end

    if value_one ~= nil then
        local x_value = nil
        local y_value = nil

        pcall(function()
            x_value = tonumber(value_one.x)
            y_value = tonumber(value_one.y)
        end)

        if x_value == nil or y_value == nil then
            pcall(function()
                x_value = tonumber(value_one[1])
                y_value = tonumber(value_one[2])
            end)
        end

        if x_value ~= nil and y_value ~= nil then
            return x_value, y_value
        end
    end

    return nil, nil
end

function flare_get_cursor_screen_position()
    if imgui.GetCursorScreenPos == nil then
        return nil, nil
    end

    local ok, value_one, value_two = pcall(imgui.GetCursorScreenPos)
    if not ok then
        return nil, nil
    end

    return flare_imgui_vec2(value_one, value_two)
end

function draw_list_add_line(draw_list, x1, y1, x2, y2, colour, thickness)
    if draw_list == nil then return false end

    local line_thickness = thickness or 1.0
    local drawn = false

    -- Scalar-coordinate member form.
    drawn = pcall(function()
        draw_list:AddLine(x1, y1, x2, y2, colour, line_thickness)
    end)

    -- Vector/table member form used by several FlyWithLua NG+ builds.
    if not drawn then
        drawn = pcall(function()
            draw_list:AddLine(
                { x = x1, y = y1 },
                { x = x2, y = y2 },
                colour,
                line_thickness
            )
        end)
    end

    if not drawn then
        drawn = pcall(function()
            draw_list:AddLine(
                { x1, y1 },
                { x2, y2 },
                colour,
                line_thickness
            )
        end)
    end

    -- Namespace forms exposed by some bindings.
    if not drawn and imgui.AddLine ~= nil then
        drawn = pcall(
            imgui.AddLine,
            draw_list,
            x1,
            y1,
            x2,
            y2,
            colour,
            line_thickness
        )
    end

    if not drawn and imgui.AddLine ~= nil then
        drawn = pcall(
            imgui.AddLine,
            draw_list,
            { x = x1, y = y1 },
            { x = x2, y = y2 },
            colour,
            line_thickness
        )
    end

    return drawn
end

function draw_list_add_text(draw_list, x, y, colour, text)
    if draw_list == nil then return false end

    local drawn = false

    drawn = pcall(function()
        draw_list:AddText(x, y, colour, text)
    end)

    if not drawn then
        drawn = pcall(function()
            draw_list:AddText({ x = x, y = y }, colour, text)
        end)
    end

    if not drawn then
        drawn = pcall(function()
            draw_list:AddText({ x, y }, colour, text)
        end)
    end

    if not drawn and imgui.AddText ~= nil then
        drawn = pcall(imgui.AddText, draw_list, x, y, colour, text)
    end

    if not drawn and imgui.AddText ~= nil then
        drawn = pcall(
            imgui.AddText,
            draw_list,
            { x = x, y = y },
            colour,
            text
        )
    end

    return drawn
end

function flare_push_text_colour(colour)
    if imgui.PushStyleColor == nil
        or imgui.constant == nil
        or imgui.constant.Col == nil
        or imgui.constant.Col.Text == nil
    then
        return false
    end

    return pcall(
        imgui.PushStyleColor,
        imgui.constant.Col.Text,
        colour
    )
end

function flare_pop_style_colour(was_pushed)
    if was_pushed and imgui.PopStyleColor ~= nil then
        pcall(imgui.PopStyleColor, 1)
    end
end

function draw_coloured_bold_text(text, colour)
    -- First use the normal ImGui text path with a temporary text colour.
    -- This is the most reliable option across FlyWithLua NG+ versions.
    local colour_pushed = flare_push_text_colour(colour)

    -- Simulate a bold weight by drawing a second copy one pixel to the right
    -- whenever the draw-list API is available. The regular ImGui text remains
    -- as a guaranteed fallback and also advances the cursor correctly.
    local text_x, text_y = flare_get_cursor_screen_position()
    imgui.TextUnformatted(text)

    if text_x ~= nil
        and text_y ~= nil
        and imgui.GetWindowDrawList ~= nil
    then
        local draw_list = imgui.GetWindowDrawList()
        draw_list_add_text(draw_list, text_x + 1.0, text_y, colour, text)
    end

    flare_pop_style_colour(colour_pushed)
end

function draw_dashed_vertical_line(
    draw_list,
    x,
    top,
    bottom,
    colour,
    thickness,
    dash_length,
    gap_length
)
    local y = top
    local dash = dash_length or 7.0
    local gap = gap_length or 4.0

    while y < bottom do
        local dash_bottom = math.min(bottom, y + dash)
        draw_list_add_line(
            draw_list,
            x,
            y,
            x,
            dash_bottom,
            colour,
            thickness or 2.0
        )
        y = dash_bottom + gap
    end
end



function draw_list_add_rect_filled(
    draw_list,
    x1,
    y1,
    x2,
    y2,
    colour
)
    -- Compatibility wrapper for the different ImGui calling conventions
    -- exposed by FlyWithLua NG and NG+ builds.
    if draw_list == nil then
        return false
    end

    local drawn = pcall(function()
        draw_list:AddRectFilled(x1, y1, x2, y2, colour)
    end)

    if not drawn then
        drawn = pcall(function()
            draw_list:AddRectFilled(
                { x = x1, y = y1 },
                { x = x2, y = y2 },
                colour
            )
        end)
    end

    if not drawn then
        drawn = pcall(function()
            draw_list:AddRectFilled(
                { x1, y1 },
                { x2, y2 },
                colour
            )
        end)
    end

    if not drawn and imgui.AddRectFilled ~= nil then
        drawn = pcall(
            imgui.AddRectFilled,
            draw_list,
            x1,
            y1,
            x2,
            y2,
            colour
        )
    end

    return drawn
end

function draw_text_horizontal_marker(
    x_one,
    x_two,
    y,
    colour
)
    -- Last-resort fallback when no draw-list primitive is available.
    -- Repeated dash glyphs produce a visible horizontal reference.
    if imgui.SetCursorScreenPos == nil then
        return false
    end

    local restore_x, restore_y = flare_get_cursor_screen_position()
    local x = x_one
    local drew_anything = false

    while x < x_two do
        if flare_set_cursor_screen_position(x, y - 7.0) then
            local colour_pushed = flare_push_text_colour(colour)
            imgui.TextUnformatted("-")
            flare_pop_style_colour(colour_pushed)
            drew_anything = true
        end
        x = x + 10.0
    end

    if restore_x ~= nil and restore_y ~= nil then
        flare_set_cursor_screen_position(restore_x, restore_y)
    end

    return drew_anything
end

function draw_dashed_horizontal_line(
    draw_list,
    x_one,
    x_two,
    y,
    colour,
    thickness,
    dash_length,
    gap_length
)
    ------------------------------------------------------------------
    -- RUNWAY CENTRELINE REFERENCE
    --
    -- Filled rectangles are used instead of AddLine(). Some FlyWithLua
    -- ImGui bindings accept horizontal AddLine calls without displaying
    -- them reliably, while filled rectangles are consistently rendered.
    ------------------------------------------------------------------
    local dash = math.max(2.0, dash_length or 10.0)
    local gap = math.max(1.0, gap_length or 6.0)
    local line_thickness = math.max(1.0, thickness or 2.0)
    local half_thickness = line_thickness * 0.5
    local current_x = x_one

    while current_x < x_two do
        local dash_end_x = math.min(current_x + dash, x_two)

        local segment_drawn = draw_list_add_rect_filled(
            draw_list,
            current_x,
            y - half_thickness,
            dash_end_x,
            y + half_thickness,
            colour
        )

        if not segment_drawn then
            segment_drawn = draw_list_add_line(
                draw_list,
                current_x,
                y,
                dash_end_x,
                y,
                colour,
                line_thickness
            )
        end

        current_x = dash_end_x + gap
    end

    -- Some bindings report success without rendering the primitive. Draw a
    -- text-based dashed reference as an additional compatibility layer.
    draw_text_horizontal_marker(x_one, x_two, y, colour)
end

function flare_set_cursor_screen_position(x, y)
    if imgui.SetCursorScreenPos == nil then
        return false
    end

    local success = pcall(imgui.SetCursorScreenPos, x, y)

    if not success then
        success = pcall(
            imgui.SetCursorScreenPos,
            { x = x, y = y }
        )
    end

    if not success then
        success = pcall(imgui.SetCursorScreenPos, { x, y })
    end

    return success
end

function draw_text_vertical_marker(
    x,
    top,
    bottom,
    colour,
    marker_label,
    label_offset
)
    -- Fallback for FlyWithLua builds whose ImGui draw-list methods are not
    -- exposed. Repeated coloured text glyphs form a visible dashed marker.
    if imgui.SetCursorScreenPos == nil then
        return false
    end

    local restore_x, restore_y = flare_get_cursor_screen_position()
    local y = top
    local drew_anything = false

    while y < bottom do
        if flare_set_cursor_screen_position(x, y) then
            local colour_pushed = flare_push_text_colour(colour)
            imgui.TextUnformatted("|")
            flare_pop_style_colour(colour_pushed)
            drew_anything = true
        end
        y = y + 11.0
    end

    if flare_set_cursor_screen_position(
        x + (label_offset or -18.0),
        top + 1.0
    ) then
        local colour_pushed = flare_push_text_colour(colour)
        imgui.TextUnformatted(marker_label)
        flare_pop_style_colour(colour_pushed)
        drew_anything = true
    end

    if restore_x ~= nil and restore_y ~= nil then
        flare_set_cursor_screen_position(restore_x, restore_y)
    end

    return drew_anything
end

function draw_time_mapped_curve(
    draw_list,
    time_values,
    values,
    minimum,
    maximum,
    plot_x,
    plot_y,
    plot_width,
    plot_height,
    duration,
    colour,
    thickness
)
    if draw_list == nil
        or #time_values < 2
        or #values < 2
        or duration <= 0.0
    then
        return
    end

    local sample_count = math.min(#time_values, #values)
    local left = plot_x + 4.0
    local right = plot_x + plot_width - 4.0
    local top = plot_y + 4.0
    local bottom = plot_y + plot_height - 4.0
    local value_range = math.max(0.000001, maximum - minimum)
    local previous_x = nil
    local previous_y = nil

    for index = 1, sample_count do
        local sample_time = tonumber(time_values[index]) or 0.0

        if sample_time >= 0.0 and sample_time <= duration then
            local time_ratio = clamp(sample_time / duration, 0.0, 1.0)
            local value_ratio = clamp(
                ((tonumber(values[index]) or 0.0) - minimum) / value_range,
                0.0,
                1.0
            )
            local current_x = left + time_ratio * (right - left)
            local current_y = bottom - value_ratio * (bottom - top)

            if previous_x ~= nil then
                draw_list_add_line(
                    draw_list,
                    previous_x,
                    previous_y,
                    current_x,
                    current_y,
                    colour,
                    thickness or 1.5
                )
            end

            previous_x = current_x
            previous_y = current_y
        end
    end
end


function flare_graph_build_flare_display_series(source_values, post_touchdown_seconds)
    ------------------------------------------------------------------
    -- 50 FT CAPTURE-RELATIVE DISPLAY TIME
    --
    -- Each airborne flare graph begins at the original 50 ft radio-altitude
    -- capture point. Its endpoint is supplied by the caller:
    --
    --     vertical speed        : touchdown
    --     pitch / radio altitude  : touchdown + configured extension
    --
    -- The FLARE marker is positioned later on the same axis at its detected
    -- time. This preserves the complete pre-flare picture for analysis.
    ------------------------------------------------------------------
    local display_times = {}
    local display_values = {}

    local touchdown_time = flare_graph_touchdown_time_s
    local end_time = nil
    local extension_seconds = tonumber(post_touchdown_seconds)

    if extension_seconds == nil then
        extension_seconds = FLARE_GRAPH_POST_TOUCHDOWN_SECONDS
    end

    extension_seconds = math.max(0.0, extension_seconds)

    if touchdown_time ~= nil then
        end_time = touchdown_time + extension_seconds
    end

    for index = 1, math.min(#flare_graph_time_s, #source_values) do
        local sample_time =
            tonumber(flare_graph_time_s[index]) or 0.0

        if end_time == nil or sample_time <= end_time then
            display_times[#display_times + 1] = sample_time
            display_values[#display_values + 1] =
                source_values[index]
        else
            break
        end
    end

    -- Use the exact requested display endpoint for the X axis. The recorder
    -- samples at 20 Hz, so the last physical sample may occur a few
    -- hundredths of a second before touchdown + 2.00 s.
    if end_time ~= nil and #display_times > 0 then
        display_times[#display_times] = end_time
    end

    return display_times, display_values
end

function flare_graph_build_rollout_display_series()
    -- Build a touchdown-relative rollout series for lateral deviation only.
    -- The rollout time axis starts at 0.00 s at touchdown and continues until
    -- 30 kt groundspeed or until the runway-exit detector trims the recording.
    --
    -- Values remain stored in real metres in this display series.
    -- The visual-only 1:10 compression is applied later, inside the plotting
    -- function, so headers, scale labels and overlays continue to report the
    -- actual measured lateral deviation.
    local display_times = {}
    local display_values = {}
    local touchdown_time = flare_graph_touchdown_time_s

    if touchdown_time == nil then
        return display_times, display_values
    end

    for index = 1, math.min(
        #flare_graph_time_s,
        #flare_graph_lateral_deviation_m
    ) do
        local absolute_time = tonumber(flare_graph_time_s[index]) or 0.0

        if absolute_time >= touchdown_time then
            display_times[#display_times + 1] =
                math.max(0.0, absolute_time - touchdown_time)
            display_values[#display_values + 1] =
                flare_graph_lateral_deviation_m[index] or 0.0
        end
    end

    return display_times, display_values
end


function draw_time_axis_seconds(
    draw_list,
    plot_x,
    plot_y,
    plot_width,
    plot_height,
    duration
)
    ------------------------------------------------------------------
    -- TIME AXIS IN SECONDS
    --
    -- Draw eleven evenly spaced tick marks below the plot:
    --     0%, 10%, 20%, ... 90%, 100% of the displayed duration.
    --
    -- This helper draws tick marks only. Labels are rendered once by
    -- draw_time_axis_labels_seconds(), directly below their matching ticks.
    ------------------------------------------------------------------
    if draw_list == nil
        or plot_x == nil
        or plot_y == nil
        or duration == nil
        or duration < 0.0
    then
        return
    end

    local axis_y = plot_y + plot_height - 2.0
    local tick_top = axis_y - 5.0
    local tick_bottom = axis_y
    local axis_colour = 0xFFD8D8D8
    local tick_count = 10

    for tick_index = 0, tick_count do
        local ratio = tick_index / tick_count
        local tick_x = plot_x + 4.0
            + ratio * (plot_width - 8.0)

        draw_list_add_line(
            draw_list,
            tick_x,
            tick_top,
            tick_x,
            tick_bottom,
            axis_colour,
            1.0
        )
    end
end


function flare_axis_text_width(text)
    -- Use ImGui's measured text width when available. Fall back to a
    -- conservative monospace estimate for older FlyWithLua builds.
    if imgui.CalcTextSize ~= nil then
        local ok, width = pcall(imgui.CalcTextSize, text)

        if ok and tonumber(width) ~= nil then
            return tonumber(width)
        end
    end

    return string.len(text or "") * 7.0
end

function draw_time_axis_labels_seconds(
    plot_x,
    plot_y,
    plot_width,
    plot_height,
    duration
)
    ------------------------------------------------------------------
    -- ALIGNED X-AXIS LABELS
    --
    -- Labels are positioned directly under their corresponding 10% tick.
    -- The first label is aligned with the left plot edge and represents:
    --     flare graphs  : 50 ft RA
    --     rollout graph : touchdown
    --
    -- The last label is aligned with the right plot edge and represents:
    --     flare graphs  : touchdown + 2.00 s
    --     rollout graph : end of rollout recording
    ------------------------------------------------------------------
    if plot_x == nil
        or plot_y == nil
        or plot_width == nil
        or plot_height == nil
        or duration == nil
        or duration < 0.0
        or imgui.TextUnformatted == nil
    then
        return
    end

    local restore_x, restore_y =
        flare_get_cursor_screen_position()

    local label_y = plot_y + plot_height + 3.0
    local left_x = plot_x + 4.0
    local usable_width = plot_width - 8.0
    local tick_count = 10
    local colour_pushed = flare_push_text_colour(0xFFD8D8D8)

    for tick_index = 0, tick_count do
        local ratio = tick_index / tick_count
        local tick_x = left_x + ratio * usable_width
        local time_seconds = duration * ratio
        local label = string.format("%.1f", time_seconds)

        if tick_index == 0 then
            label = "0.0 s"
        elseif tick_index == tick_count then
            label = string.format("%.1f s", duration)
        end

        local text_width = flare_axis_text_width(label)
        local label_x = tick_x - text_width * 0.5

        if tick_index == 0 then
            label_x = left_x
        elseif tick_index == tick_count then
            label_x = left_x + usable_width - text_width
        end

        if flare_set_cursor_screen_position(label_x, label_y) then
            imgui.TextUnformatted(label)
        end
    end

    flare_pop_style_colour(colour_pushed)

    -- Reserve enough vertical space so the next graph header cannot overlap
    -- the axis labels.
    if restore_x ~= nil and restore_y ~= nil then
        flare_set_cursor_screen_position(
            restore_x,
            math.max(restore_y, label_y + 18.0)
        )
    end
end

function draw_flare_plot(
    label,
    values,
    unit,
    default_min,
    default_max,
    curve_colour,
    time_values,
    preflare_marker_time_s,
    flare_marker_time_s,
    touchdown_marker_time_s,
    draw_zero_reference
)
    -- Statistics, Y-scale text and sample overlays always use the original
    -- physical values supplied by the caller.
    local statistics_values = values
    local plot_values = values

    ------------------------------------------------------------------
    -- LATERAL-DEVIATION VISUAL COMPRESSION
    --
    -- For the rollout graph only, multiply values sent to the curve renderer
    -- by ROLLOUT_GRAPH_VISUAL_SCALE while preserving the real-metre scale.
    --
    -- Example:
    --     actual deviation = -1.50 m
    --     plotted position = -0.15 on an axis still labelled in real metres
    --
    -- This intentionally makes the visual excursion less dramatic without
    -- changing any measurement, touchdown result, score, CSV value or runway-
    -- exit detector threshold.
    ------------------------------------------------------------------
    if draw_zero_reference then
        plot_values = {}

        for index = 1, #values do
            plot_values[index] =
                (tonumber(values[index]) or 0.0)
                * ROLLOUT_GRAPH_VISUAL_SCALE
        end
    end

    local minimum, maximum =
        graph_min_max(
            statistics_values,
            default_min,
            default_max,
            0.08
        )

    ------------------------------------------------------------------
    -- SYMMETRIC ROLLOUT SCALE
    --
    -- The lateral-deviation graph is centered on the runway centerline.
    -- The largest absolute measured deviation defines both Y-axis limits:
    --
    --     minimum = -absolute_limit
    --     maximum = +absolute_limit
    --
    -- This places Y = 0 exactly at mid-height. The curve itself remains
    -- visually compressed by 10, while all displayed scale values stay in
    -- real metres.
    ------------------------------------------------------------------
    if draw_zero_reference then
        local absolute_limit = math.max(
            math.abs(minimum),
            math.abs(maximum),
            0.25
        )

        minimum = -absolute_limit
        maximum = absolute_limit
    end

    local middle = (minimum + maximum) * 0.5
    local duration = 0.0
    local plot_width = 1060
    local plot_height = 132

    local graph_times = time_values or flare_graph_time_s

    if #graph_times > 0 then
        duration = tonumber(graph_times[#graph_times]) or 0.0
    end

    local overlay

    if draw_zero_reference then
        overlay = string.format(
            "%d samples | m: %.2f to %.2f | ft: %.2f to %.2f",
            #statistics_values,
            minimum,
            maximum,
            minimum * M_TO_FT,
            maximum * M_TO_FT
        )
    else
        overlay = string.format(
            "%d samples | %.2f to %.2f %s",
            #statistics_values,
            minimum,
            maximum,
            unit
        )
    end

    ------------------------------------------------------------------
    -- COLOUR-CODED PARAMETER HEADER
    --
    -- The parameter name and its complete Y-scale line use the same colour
    -- as the corresponding curve. The text is drawn with a simulated bold
    -- weight so the five parameters remain easy to identify at a glance.
    ------------------------------------------------------------------
    if draw_zero_reference then
        draw_coloured_bold_text(
            string.upper(label),
            curve_colour
        )
        draw_coloured_bold_text(string.format(
            "Y scale: MAX %.2f m / %.2f ft   MID %.2f m / %.2f ft   MIN %.2f m / %.2f ft",
            maximum,
            maximum * M_TO_FT,
            middle,
            middle * M_TO_FT,
            minimum,
            minimum * M_TO_FT
        ), curve_colour)
    else
        draw_coloured_bold_text(string.format(
            "%s   |   Y scale: MAX %.2f %s   MID %.2f %s   MIN %.2f %s",
            string.upper(label),
            maximum,
            unit,
            middle,
            unit,
            minimum,
            unit
        ), curve_colour)
    end

    if preflare_graph_detection_time_s ~= nil then
        draw_coloured_bold_text(string.format(
            "Pre-flare detected: %.0f ft RA at t = %.2f s | phase peak %.2f %% = %.0f %% of max | threshold %.2f %% (%.0f %% of max)",
            preflare_graph_detection_ra_ft or 0.0,
            preflare_graph_detection_time_s,
            preflare_graph_detection_peak_joystick_percent or 0.0,
            (preflare_graph_detection_peak_fraction or 0.0) * 100.0,
            preflare_graph_detection_threshold_percent or 0.0,
            PREFLARE_PEAK_FRACTION * 100.0
        ), PREFLARE_COLOUR_MARKER)
    end

    if flare_graph_detection_time_s ~= nil then
        draw_coloured_bold_text(string.format(
            "Flare detected: %.0f ft RA at t = %.2f s | phase %d/%d | peak %.2f %% = %.0f %% of max %.2f %% | threshold %.2f %% (%.0f %% of max) | onset %s",
            flare_graph_detection_ra_ft or 0.0,
            flare_graph_detection_time_s,
            tonumber(flare_graph_detection_phase_index) or 0,
            tonumber(flare_graph_detection_phase_count) or 0,
            flare_graph_detection_phase_peak_percent or 0.0,
            (flare_graph_detection_phase_peak_fraction or 0.0) * 100.0,
            flare_graph_detection_max_joystick_percent or 0.0,
            flare_graph_detection_threshold_percent or 0.0,
            FLARE_MAIN_PEAK_FRACTION * 100.0,
            flare_graph_detection_onset_mode or "phase zero fallback"
        ), curve_colour)
    end

    if imgui.PlotLines ~= nil then
        local plot_x = nil
        local plot_y = nil

        plot_x, plot_y = flare_get_cursor_screen_position()

        -- PlotLines provides the graph background and clipping region. When a
        -- draw list is available, hide its index-distributed native curve and
        -- redraw the physical series from the recorded timestamps. This keeps
        -- the displayed curve and FLARE/TOUCHDOWN markers on one time axis.
        local plot_colour_pushed = false
        local custom_time_curve_available =
            plot_x ~= nil
            and plot_y ~= nil
            and imgui.GetWindowDrawList ~= nil
            and #graph_times > 1
        local native_plot_colour =
            custom_time_curve_available and 0x00000000 or curve_colour

        -- Retain the native curve as a compatibility fallback only when a
        -- custom time-mapped curve cannot be drawn.
        if imgui.PushStyleColor ~= nil
            and imgui.constant ~= nil
            and imgui.constant.Col ~= nil
            and imgui.constant.Col.PlotLines ~= nil
        then
            plot_colour_pushed = pcall(
                imgui.PushStyleColor,
                imgui.constant.Col.PlotLines,
                native_plot_colour
            )
        end

        imgui.PlotLines(
            "##" .. label,
            plot_values,
            #plot_values,
            0,
            overlay,
            minimum,
            maximum,
            plot_width,
            plot_height
        )

        flare_pop_style_colour(plot_colour_pushed)

        ------------------------------------------------------------------
        -- TRUE Y = 0 REFERENCE SERIES
        --
        -- For lateral deviation, render a second PlotLines series containing
        -- only zero values. A draw-list reference is also added below as a
        -- deliberate compatibility fallback for different FlyWithLua builds.
        ------------------------------------------------------------------
        if draw_zero_reference
            and #plot_values > 1
            and plot_x ~= nil
            and plot_y ~= nil
            and flare_set_cursor_screen_position ~= nil
        then
            local zero_values = {}

            for zero_index = 1, #plot_values do
                zero_values[zero_index] = 0.0
            end

            local after_plot_x, after_plot_y =
                flare_get_cursor_screen_position()

            local zero_plot_colour_pushed = false
            local zero_frame_colour_pushed = false

            if imgui.PushStyleColor ~= nil
                and imgui.constant ~= nil
                and imgui.constant.Col ~= nil
            then
                if imgui.constant.Col.PlotLines ~= nil then
                    zero_plot_colour_pushed = pcall(
                        imgui.PushStyleColor,
                        imgui.constant.Col.PlotLines,
                        0xFFFFFFFF
                    )
                end

                if imgui.constant.Col.FrameBg ~= nil then
                    zero_frame_colour_pushed = pcall(
                        imgui.PushStyleColor,
                        imgui.constant.Col.FrameBg,
                        0x00000000
                    )
                end
            end

            flare_set_cursor_screen_position(plot_x, plot_y)

            imgui.PlotLines(
                "##" .. label .. "_centerline_y_zero",
                zero_values,
                #zero_values,
                0,
                "",
                minimum,
                maximum,
                plot_width,
                plot_height
            )

            flare_pop_style_colour(zero_frame_colour_pushed)
            flare_pop_style_colour(zero_plot_colour_pushed)

            if after_plot_x ~= nil and after_plot_y ~= nil then
                flare_set_cursor_screen_position(
                    after_plot_x,
                    after_plot_y
                )
            end
        end

        if plot_x ~= nil
            and plot_y ~= nil
            and imgui.GetWindowDrawList ~= nil
        then
            local draw_list = imgui.GetWindowDrawList()

            draw_time_mapped_curve(
                draw_list,
                graph_times,
                plot_values,
                minimum,
                maximum,
                plot_x,
                plot_y,
                plot_width,
                plot_height,
                duration,
                curve_colour,
                1.5
            )

            -- On the lateral-deviation graph, draw the runway centerline as a
            -- dashed horizontal line at 0 m. The aircraft trace then oscillates
            -- visually above or below this fixed reference.
            if draw_zero_reference
                and minimum <= 0.0
                and maximum >= 0.0
            then
                local reference_ratio =
                    clamp((0.0 - minimum) / math.max(0.000001, maximum - minimum), 0.0, 1.0)
                local reference_y =
                    (plot_y + plot_height - 4.0)
                    - reference_ratio * (plot_height - 8.0)

                -- Draw one continuous high-contrast reference first.
                -- This uses the exact same AddLine compatibility wrapper that
                -- already renders the coloured curves and vertical markers.
                draw_list_add_line(
                    draw_list,
                    plot_x + 4.0,
                    reference_y,
                    plot_x + plot_width - 4.0,
                    reference_y,
                    0xFFFFFFFF,
                    2.0
                )

                -- Add dashed segments over the solid baseline. If a particular
                -- FlyWithLua ImGui build cannot draw filled dash rectangles,
                -- the continuous line above remains visible.
                draw_dashed_horizontal_line(
                    draw_list,
                    plot_x + 4.0,
                    plot_x + plot_width - 4.0,
                    reference_y,
                    0xFFFFFFFF,
                    2.5,
                    14.0,
                    7.0
                )

                draw_list_add_text(
                    draw_list,
                    plot_x + 10.0,
                    reference_y - 18.0,
                    0xFFFFFFFF,
                    "Y = 0 / RUNWAY CENTERLINE"
                )
            end

            local marker_top = plot_y + 4.0
            local marker_bottom = plot_y + plot_height - 4.0
            local horizontal_inset = 4.0

            if preflare_marker_time_s ~= nil and duration > 0.0 then
                local preflare_ratio = clamp(
                    preflare_marker_time_s / duration,
                    0.0,
                    1.0
                )
                local preflare_x =
                    plot_x
                    + horizontal_inset
                    + preflare_ratio * (plot_width - 2.0 * horizontal_inset)

                draw_dashed_vertical_line(
                    draw_list,
                    preflare_x,
                    marker_top,
                    marker_bottom,
                    PREFLARE_COLOUR_MARKER,
                    2.0,
                    6.0,
                    5.0
                )
                draw_list_add_text(
                    draw_list,
                    preflare_x - 42.0,
                    marker_top + 2.0,
                    PREFLARE_COLOUR_MARKER,
                    "PRE-FLARE"
                )
            end

            if flare_marker_time_s ~= nil and duration > 0.0 then
                local marker_ratio = clamp(
                    flare_marker_time_s / duration,
                    0.0,
                    1.0
                )
                local marker_x =
                    plot_x
                    + horizontal_inset
                    + marker_ratio * (plot_width - 2.0 * horizontal_inset)

                local flare_line_drawn = draw_list_add_line(
                    draw_list,
                    marker_x,
                    marker_top,
                    marker_x,
                    marker_bottom,
                    FLARE_COLOUR_MARKER,
                    2.0
                )

                if flare_line_drawn then
                    draw_dashed_vertical_line(
                        draw_list,
                        marker_x,
                        marker_top,
                        marker_bottom,
                        FLARE_COLOUR_MARKER,
                        2.0,
                        7.0,
                        4.0
                    )
                    draw_list_add_text(
                        draw_list,
                        marker_x - 18.0,
                        marker_top + 2.0,
                        FLARE_COLOUR_MARKER,
                        "FLARE"
                    )
                else
                    draw_text_vertical_marker(
                        marker_x,
                        marker_top,
                        marker_bottom,
                        FLARE_COLOUR_MARKER,
                        "FLARE",
                        -18.0
                    )
                end
            end

            -- Touchdown can now occur before the end of the graph because
            -- recording continues through the rollout.
            local touchdown_ratio = 1.0
            if touchdown_marker_time_s ~= nil and duration > 0.0 then
                touchdown_ratio = clamp(
                    touchdown_marker_time_s / duration,
                    0.0,
                    1.0
                )
            end
            local touchdown_x =
                plot_x
                + horizontal_inset
                + touchdown_ratio * (plot_width - 2.0 * horizontal_inset)
            local touchdown_line_drawn = draw_list_add_line(
                draw_list,
                touchdown_x,
                marker_top,
                touchdown_x,
                marker_bottom,
                TOUCHDOWN_COLOUR_MARKER,
                2.0
            )

            if touchdown_line_drawn then
                draw_dashed_vertical_line(
                    draw_list,
                    touchdown_x,
                    marker_top,
                    marker_bottom,
                    TOUCHDOWN_COLOUR_MARKER,
                    2.0,
                    7.0,
                    4.0
                )
                draw_list_add_text(
                    draw_list,
                    touchdown_x - 72.0,
                    marker_top + 2.0,
                    TOUCHDOWN_COLOUR_MARKER,
                    "TOUCHDOWN"
                )
            else
                draw_text_vertical_marker(
                    touchdown_x,
                    marker_top,
                    marker_bottom,
                    TOUCHDOWN_COLOUR_MARKER,
                    "TOUCHDOWN",
                    -72.0
                )
            end

            draw_time_axis_seconds(
                draw_list,
                plot_x,
                plot_y,
                plot_width,
                plot_height,
                duration
            )

            draw_time_axis_labels_seconds(
                plot_x,
                plot_y,
                plot_width,
                plot_height,
                duration
            )
        end

        if plot_x ~= nil
            and plot_y ~= nil
            and imgui.GetWindowDrawList == nil
        then
            local marker_top = plot_y + 4.0
            local marker_bottom = plot_y + plot_height - 4.0
            local horizontal_inset = 4.0

            if preflare_marker_time_s ~= nil and duration > 0.0 then
                local preflare_ratio = clamp(
                    preflare_marker_time_s / duration,
                    0.0,
                    1.0
                )
                local preflare_x =
                    plot_x
                    + horizontal_inset
                    + preflare_ratio * (plot_width - 2.0 * horizontal_inset)

                draw_text_vertical_marker(
                    preflare_x,
                    marker_top,
                    marker_bottom,
                    PREFLARE_COLOUR_MARKER,
                    "PRE-FLARE",
                    -42.0
                )
            end

            if flare_marker_time_s ~= nil and duration > 0.0 then
                local marker_ratio = clamp(
                    flare_marker_time_s / duration,
                    0.0,
                    1.0
                )
                local marker_x =
                    plot_x
                    + horizontal_inset
                    + marker_ratio * (plot_width - 2.0 * horizontal_inset)

                draw_text_vertical_marker(
                    marker_x,
                    marker_top,
                    marker_bottom,
                    FLARE_COLOUR_MARKER,
                    "FLARE",
                    -18.0
                )
            end

            local touchdown_ratio = 1.0
            if touchdown_marker_time_s ~= nil and duration > 0.0 then
                touchdown_ratio = clamp(
                    touchdown_marker_time_s / duration,
                    0.0,
                    1.0
                )
            end

            local touchdown_x =
                plot_x
                + horizontal_inset
                + touchdown_ratio * (plot_width - 2.0 * horizontal_inset)

            draw_text_vertical_marker(
                touchdown_x,
                marker_top,
                marker_bottom,
                TOUCHDOWN_COLOUR_MARKER,
                "TOUCHDOWN",
                -72.0
            )
        end
    else
        imgui.TextUnformatted(label .. ": graph unavailable in this ImGui build")
        imgui.TextUnformatted(overlay)
    end

    -- X-axis labels are drawn directly below their graph ticks.
    imgui.Spacing()
end

function lr_flare_analysis_build(window, x, y)
    draw_coloured_bold_text(
        "FLARE ANALYSIS: VS-JOYSTICK TO TOUCHDOWN / PITCH-RA TO TOUCHDOWN + 2 S / ROLLOUT TO 30 KT",
        0xFFF0F0F0
    )
    draw_coloured_bold_text(
        "SCRIPT VERSION: " .. LANDING_MONITOR_VERSION,
        0xFFF0F0F0
    )
    imgui.Separator()

    if flare_graph_recording then
        imgui.TextUnformatted(string.format(
            "Recording in progress: %d samples",
            #flare_graph_time_s
        ))
        return
    end

    if not flare_graph_ready or #flare_graph_time_s < 2 then
        imgui.TextUnformatted("No completed flare and rollout recording is available.")
        imgui.TextUnformatted("Vertical speed and filtered joystick are displayed to touchdown; pitch and radio altitude continue to touchdown + 2 s. Lateral deviation continues through rollout.")
        imgui.TextUnformatted("After the landing result is finalized, this window can open automatically when the parking brake is applied.")
        return
    end

    if result_runway_detected then
        imgui.TextUnformatted(string.format(
            "Airport / Runway : %s RWY %s",
            tostring(result_airport_icao or ""),
            tostring(result_runway_name or "")
        ))
    else
        imgui.TextUnformatted("Airport / Runway : not detected")
    end
    imgui.Spacing()

    local flare_time_vs, flare_values_vs =
        flare_graph_build_flare_display_series(
            flare_graph_vertical_speed_fpm,
            0.0
        )
    -- Display exactly the filtered detector signal used by the algorithm.
    -- Its values and timestamps already use the 50-ft capture reference and
    -- end at the exact touchdown marker.
    local flare_time_yoke = flare_graph_filtered_yoke_time_s
    local flare_values_yoke = flare_graph_filtered_yoke_pitch_percent
    local flare_time_pitch, flare_values_pitch =
        flare_graph_build_flare_display_series(
            flare_graph_pitch_deg
        )
    local flare_time_ra, flare_values_ra =
        flare_graph_build_flare_display_series(
            flare_graph_radio_altitude_ft
        )
    local rollout_times, rollout_values =
        flare_graph_build_rollout_display_series()

    local vertical_speed_duration =
        (#flare_time_vs > 0 and flare_time_vs[#flare_time_vs]) or 0.0
    local joystick_duration =
        (#flare_time_yoke > 0 and flare_time_yoke[#flare_time_yoke]) or 0.0
    local pitch_ra_duration =
        (#flare_time_pitch > 0 and flare_time_pitch[#flare_time_pitch]) or 0.0
    local rollout_duration =
        (#rollout_times > 0 and rollout_times[#rollout_times]) or 0.0

    -- Marker times use the original 50 ft capture reference, matching the
    -- four aerodynamic flare graphs.
    local preflare_marker_time_relative =
        preflare_graph_detection_time_s
    local flare_marker_time_relative =
        flare_graph_detection_time_s
    local touchdown_marker_time_relative =
        flare_graph_touchdown_time_s

    imgui.TextUnformatted(string.format(
        "Joystick axis 0.0 to %.2f s (50 ft RA to touchdown only)   |   Pitch/RA axis 0.0 to %.2f s (touchdown + 2 s)   |   Sampling %.0f Hz",
        joystick_duration,
        pitch_ra_duration,
        1.0 / FLARE_GRAPH_SAMPLE_INTERVAL_S
    ))
    imgui.TextUnformatted(string.format(
        "Vertical-speed axis 0.0 to %.2f s (50 ft RA to touchdown only)   |   Rollout axis 0.0 to %.2f s (touchdown to stop)",
        vertical_speed_duration,
        rollout_duration
    ))
    imgui.TextUnformatted(string.format(
        "Detection after touchdown: phase peak %.0f%% of max; effective onset %.0f%% of phase max slope sustained %.2f s; PRE-FLARE %.0f%%",
        FLARE_MAIN_PEAK_FRACTION * 100.0,
        FLARE_EFFECTIVE_SLOPE_FRACTION * 100.0,
        FLARE_EFFECTIVE_SLOPE_CONFIRM_S,
        PREFLARE_PEAK_FRACTION * 100.0
    ))
    imgui.Spacing()

    draw_flare_plot(
        "Vertical Speed (ft/min)",
        flare_values_vs,
        "ft/min",
        -1000.0,
        200.0,
        FLARE_COLOUR_VERTICAL_SPEED,
        flare_time_vs,
        preflare_marker_time_relative,
        flare_marker_time_relative,
        touchdown_marker_time_relative,
        false
    )
    draw_flare_plot(
        "Filtered Longitudinal Joystick Deflection (%)",
        flare_values_yoke,
        "%",
        -100.0,
        100.0,
        FLARE_COLOUR_YOKE,
        flare_time_yoke,
        preflare_marker_time_relative,
        flare_marker_time_relative,
        touchdown_marker_time_relative,
        false
    )
    draw_flare_plot(
        "Aircraft Pitch (deg)",
        flare_values_pitch,
        "deg",
        -5.0,
        15.0,
        FLARE_COLOUR_PITCH,
        flare_time_pitch,
        preflare_marker_time_relative,
        flare_marker_time_relative,
        touchdown_marker_time_relative,
        false
    )
    draw_flare_plot(
        "Radio Altimeter (ft)",
        flare_values_ra,
        "ft",
        0.0,
        FLARE_GRAPH_START_RA_FT,
        FLARE_COLOUR_RADIO_ALTITUDE,
        flare_time_ra,
        preflare_marker_time_relative,
        flare_marker_time_relative,
        touchdown_marker_time_relative,
        false
    )
    draw_flare_plot(
        "Lateral Deviation from Runway Centerline (+right / -left)",
        rollout_values,
        "m",
        -20.0,
        20.0,
        FLARE_COLOUR_LATERAL_DEVIATION,
        rollout_times,
        nil,
        nil,
        0.0,
        true
    )

    imgui.Separator()
    if preflare_graph_detection_time_s ~= nil then
        draw_coloured_bold_text(
            string.format(
                "---- PRE-FLARE (%.0f ft RA / peak %.2f %% = %.0f %% of max / %.0f %% threshold %.2f %%)",
                preflare_graph_detection_ra_ft or 0.0,
                preflare_graph_detection_peak_joystick_percent or 0.0,
                (preflare_graph_detection_peak_fraction or 0.0) * 100.0,
                PREFLARE_PEAK_FRACTION * 100.0,
                preflare_graph_detection_threshold_percent or 0.0
            ),
            PREFLARE_COLOUR_MARKER
        )
    else
        draw_coloured_bold_text(
            "---- PRE-FLARE NOT DETECTED",
            PREFLARE_COLOUR_MARKER
        )
    end

    if flare_graph_detection_time_s ~= nil then
        draw_coloured_bold_text(
            string.format(
                "---- FLARE (%.0f ft RA / phase %d of %d / peak %.2f %% = %.0f %% of max %.2f %% / %.0f %% threshold %.2f %% / onset %s)",
                flare_graph_detection_ra_ft or 0.0,
                tonumber(flare_graph_detection_phase_index) or 0,
                tonumber(flare_graph_detection_phase_count) or 0,
                flare_graph_detection_phase_peak_percent or 0.0,
                (flare_graph_detection_phase_peak_fraction or 0.0) * 100.0,
                flare_graph_detection_max_joystick_percent or 0.0,
                FLARE_MAIN_PEAK_FRACTION * 100.0,
                flare_graph_detection_threshold_percent or 0.0,
                flare_graph_detection_onset_mode or "phase zero fallback"
            ),
            FLARE_COLOUR_MARKER
        )
    else
        draw_coloured_bold_text(
            string.format(
                "---- FLARE NOT DETECTED (ascending phases %d / maximum %.2f %% / required phase peak %.2f %%)",
                tonumber(flare_graph_detection_phase_count) or 0,
                flare_graph_detection_max_joystick_percent or 0.0,
                flare_graph_detection_threshold_percent or 0.0
            ),
            FLARE_COLOUR_MARKER
        )
    end
    draw_coloured_bold_text(
        string.format(
            "---- SCORE DISTANCE START: %s at %.0f ft RA / %.0f m to touchdown",
            result_score_distance_start_mode == "MID_PRE-FLARE_FLARE"
                and "MID PRE-FLARE / FLARE"
                or "FLARE",
            (tonumber(result_score_distance_start_agl_m) or 0.0) * M_TO_FT,
            tonumber(result_score_flare_distance_m) or 0.0
        ),
        0xFFF0F0F0
    )
    draw_coloured_bold_text(
        string.format(
            "---- TOUCHDOWN (t = %.2f s)",
            flare_graph_touchdown_time_s or 0.0
        ),
        TOUCHDOWN_COLOUR_MARKER
    )
    if detected_runway == nil then
        draw_coloured_bold_text(
            "Lateral deviation unavailable: landing runway was not detected",
            FLARE_COLOUR_LATERAL_DEVIATION
        )
    end

    if flare_graph_runway_exit_time_s ~= nil then
        draw_coloured_bold_text(
            string.format(
                "---- RUNWAY EXIT CUT (t = %.2f s)",
                flare_graph_runway_exit_time_s
            ),
            FLARE_COLOUR_LATERAL_DEVIATION
        )
    else
        draw_coloured_bold_text(
            "Recording ended at 30 kt groundspeed",
            FLARE_COLOUR_LATERAL_DEVIATION
        )
    end
end

function lr_flare_analysis_closed(window)
    flare_graph_window = nil
    flare_graph_window_visible = false
    startup_flare_analysis_visible = false
    save_display_settings()
end

function lr_create_flare_analysis_window()
    if flare_graph_window ~= nil then
        flare_graph_window_visible = true
        return false
    end

    local created, new_window = pcall(
        float_wnd_create,
        FLARE_GRAPH_WINDOW_WIDTH,
        FLARE_GRAPH_WINDOW_HEIGHT,
        1,
        true
    )

    if not created or new_window == nil then
        logMsg("[Landing Monitor] Unable to create Flare & Rollout Analysis window.")
        flare_graph_window = nil
        flare_graph_window_visible = false
        return false
    end

    flare_graph_window = new_window
    pcall(
        float_wnd_set_title,
        flare_graph_window,
        "Landing Monitor - Flare & Rollout Analysis - "
        .. LANDING_MONITOR_VERSION
    )
    pcall(
        float_wnd_set_imgui_builder,
        flare_graph_window,
        "lr_flare_analysis_build"
    )
    pcall(
        float_wnd_set_onclose,
        flare_graph_window,
        "lr_flare_analysis_closed"
    )
    flare_graph_window_visible = true
    logMsg("[Landing Monitor] Flare & Rollout Analysis window created.")
    return true
end

function lr_show_landing_summary_window(persist_preference)
    lr_create_window()
    lr_window_visible = (lr_window ~= nil)

    if persist_preference ~= false then
        startup_landing_summary_visible = lr_window_visible
        save_display_settings()
    end
end

function lr_hide_landing_summary_window(persist_preference)
    if lr_window ~= nil then
        local window_to_destroy = lr_window
        lr_window = nil
        lr_window_visible = false
        landing_monitor_destroy_window(window_to_destroy)
    else
        lr_window_visible = false
    end

    if persist_preference ~= false then
        startup_landing_summary_visible = false
        save_display_settings()
    end
end


function lr_show_flare_analysis_window(persist_preference)
    lr_create_flare_analysis_window()
    flare_graph_window_visible = (flare_graph_window ~= nil)

    if persist_preference ~= false then
        startup_flare_analysis_visible = flare_graph_window_visible
        save_display_settings()
    end
end

function lr_hide_flare_analysis_window(persist_preference)
    if flare_graph_window ~= nil then
        local window_to_destroy = flare_graph_window
        flare_graph_window = nil
        flare_graph_window_visible = false
        landing_monitor_destroy_window(window_to_destroy)
    else
        flare_graph_window_visible = false
    end

    if persist_preference ~= false then
        startup_flare_analysis_visible = false
        save_display_settings()
    end
end



function lr_request_hud_visibility(should_show, persist_preference)
    pending_hud_window_action =
        should_show and WINDOW_ACTION_SHOW or WINDOW_ACTION_HIDE
    pending_hud_window_persist = (persist_preference ~= false)
end

function lr_request_landing_summary_visibility(should_show, persist_preference)
    pending_landing_window_action =
        should_show and WINDOW_ACTION_SHOW or WINDOW_ACTION_HIDE
    pending_landing_window_persist = (persist_preference ~= false)
end

function lr_request_flare_analysis_visibility(should_show, persist_preference)
    pending_flare_window_action =
        should_show and WINDOW_ACTION_SHOW or WINDOW_ACTION_HIDE
    pending_flare_window_persist = (persist_preference ~= false)
end

function lr_request_toggle_hud_window()
    lr_request_hud_visibility(not lr_hud_window_visible, true)
end

function lr_request_toggle_landing_summary_window()
    lr_request_landing_summary_visibility(not lr_window_visible, true)
end

function lr_request_toggle_flare_analysis_window()
    lr_request_flare_analysis_visibility(not flare_graph_window_visible, true)
end

function lr_process_deferred_window_actions()
    ------------------------------------------------------------------
    -- DEDICATED AUTOMATIC POST-LANDING OPEN REQUEST
    --
    -- This flag cannot be overwritten by manual menu action slots. Creation
    -- occurs here in the normal flight loop, preserving FlyWithLua window
    -- safety while making the automatic path independent and retryable.
    ------------------------------------------------------------------
    if post_landing_deferred_open_requested then
        post_landing_deferred_open_requested = false

        if lr_window == nil then
            lr_show_landing_summary_window(false)
        end

        if flare_graph_window == nil then
            lr_show_flare_analysis_window(false)
        end
    end

    local hud_action = pending_hud_window_action
    local hud_persist = pending_hud_window_persist
    pending_hud_window_action = WINDOW_ACTION_NONE

    if hud_action == WINDOW_ACTION_SHOW then
        lr_show_hud_window(hud_persist)
    elseif hud_action == WINDOW_ACTION_HIDE then
        lr_hide_hud_window(hud_persist)
    end

    local landing_action = pending_landing_window_action
    local landing_persist = pending_landing_window_persist
    pending_landing_window_action = WINDOW_ACTION_NONE

    if landing_action == WINDOW_ACTION_SHOW then
        lr_show_landing_summary_window(landing_persist)
    elseif landing_action == WINDOW_ACTION_HIDE then
        lr_hide_landing_summary_window(landing_persist)
    end

    local flare_action = pending_flare_window_action
    local flare_persist = pending_flare_window_persist
    pending_flare_window_action = WINDOW_ACTION_NONE

    if flare_action == WINDOW_ACTION_SHOW then
        lr_show_flare_analysis_window(flare_persist)
    elseif flare_action == WINDOW_ACTION_HIDE then
        lr_hide_flare_analysis_window(flare_persist)
    end

    if pending_position_apply then
        pending_position_apply = false
        lr_apply_selected_position()
    end
end

-- Load persistent UI choices before registering checked menu entries so their
-- initial state matches the saved visibility preferences.
load_display_settings()

-- Three independent checked FlyWithLua menu entries.
add_macro(
    "Landing Monitor: Compact Real-Time HUD",
    "lr_request_hud_visibility(true, true)",
    "lr_request_hud_visibility(false, true)",
    "deactivate"
)

add_macro(
    "Landing Monitor: Landing Monitor (Touchdown Score)",
    "lr_request_landing_summary_visibility(true, true)",
    "lr_request_landing_summary_visibility(false, true)",
    "deactivate"
)

add_macro(
    "Landing Monitor: Flare & Rollout Analysis",
    "lr_request_flare_analysis_visibility(true, true)",
    "lr_request_flare_analysis_visibility(false, true)",
    "deactivate"
)

create_command(
    "landing_monitor/toggle_compact_hud",
    "Toggle Landing Monitor compact real-time HUD",
    "lr_request_toggle_hud_window()",
    "",
    ""
)

create_command(
    "landing_monitor/toggle_landing_monitor",
    "Toggle Landing Monitor touchdown and score window",
    "lr_request_toggle_landing_summary_window()",
    "",
    ""
)

create_command(
    "landing_monitor/toggle_flare_analysis",
    "Toggle Landing Monitor Flare & Rollout Analysis window",
    "lr_request_toggle_flare_analysis_window()",
    "",
    ""
)

function lr_reset_hud_position()
    -- Use the same deferred path as the Settings window and commands.
    lr_request_hud_visibility(true, true)
    lr_request_apply_selected_position()
end

add_macro(
    "Landing Monitor: reset overlay position",
    "lr_reset_hud_position()"
)

add_macro(
    "Landing Monitor: open settings",
    "lr_create_settings_window()",
    "",
    "deactivate"
)

add_macro(
    "Landing Monitor: rebuild runway database",
    "rebuild_runway_database()",
    "",
    "deactivate"
)

function lr_check_screen_resolution()
    apply_main_window_position(false)
end

-- Register recurring callbacks supported by FlyWithLua NG.
do_every_frame("landing_monitor_update()")
do_sometimes("lr_check_screen_resolution()")

-- Initialize runtime data after all declarations. Persistent display-item
-- selections and positions are restored, but all floating windows remain closed
-- until requested manually or opened by the post-landing parking-brake option.
logMsg("[Landing Monitor] Version " .. LANDING_MONITOR_VERSION .. " loaded.")
load_csv_separator_setting()
initialize_runway_database()

lr_hud_window_visible = false
lr_window_visible = false
flare_graph_window_visible = false
post_landing_deferred_open_requested = false

-- Normalize the configuration file and record the closed startup state.
save_display_settings()
