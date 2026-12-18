--[[
================================================================================
 Runway Approach + Touchdown Analyzer  (FlyWithLua prototype)
--------------------------------------------------------------------------------
 Features:
   A) Read the global apt.dat, locate the "nearest airport".
   B) Dynamic approach tracking: when the aircraft's along-track projected
      distance to a runway threshold reaches a trigger, pop up a 2D runway
      diagram with a live moving dot + track trail, an AGL color bar, and a
      speed/vertical-speed readout column.
   C) Touchdown detection: on the airborne->ground transition, snapshot the
      aircraft position/heading and compare against runway geometry to derive
      which runway, distance from threshold, and centerline offset (L/R).
 Data: Global Scenery/Global Airports/Earth nav data/apt.dat (version 1200)
        - row 1   land airport header : 1 <elev_ft> 0 0 <ICAO> <Name>
        - row 100 land runway : t9=num t10=lat t11=lon t12=disp ... t18=num t19=lat t20=lon t21=disp
        - row 101 water runway / row 102 helipad (single point)
 Geometry: equirectangular projection (meters) maps the two ends + aircraft
        onto a local plane; projection along the centerline gives the
        distance-from-threshold, the perpendicular component gives the signed
        centerline offset (-> left/right).
 Scope: current/nearest airport only; reads the global apt.dat only
        (Custom Scenery overrides are not handled).
================================================================================
]]

--------------------------------------------------------------------------------
-- Config
--------------------------------------------------------------------------------
local APT_DAT = SYSTEM_DIRECTORY ..
    "Global Scenery/Global Airports/Earth nav data/apt.dat"
local CACHE   = SCRIPT_DIRECTORY .. "runway_thresholds_index.cache"
local SELECT_RADIUS_NM = 60       -- beyond this distance => "no airport nearby"
local REFRESH_SEC      = 1.0      -- nearest-airport recompute interval
local END_TOL_M        = 150      -- along-track tolerance past both runway ends (m)
local SHOW_SEC         = 20       -- panel auto-hide time after it appears (s)
local AIRBORNE_ARM_SEC = 8        -- must stay airborne >= this to arm landing detect (filters takeoff flutter/bounce)
local ARM_AGL_M        = 15       -- or ever reached this AGL (m) => "really flew" => armed
local POPUP_DIST_FT    = 1500      -- projected distance to threshold <= this (ft) pops up the panel (info only until threshold)
local APPROACH_ALIGN   = 35       -- heading vs runway bearing diff <= this to count as approaching it (deg)
local APPROACH_LAT_M   = 60       -- approach lateral offset tolerance (m)
local TRAIL_MIN_M      = 2.5      -- minimum movement to sample a trail point (m)
local ABANDON_AGL_M    = 60       -- if not landed yet and climbing above this => abandon (go-around)
local POPUP_MAX_VS_FPM = 200      -- vertical speed >= this counts as climbing => no popup (climb-out vs approach descent)
local VREF_FIXED       = 130      -- fallback Vref (kt) when acf_Vso is unavailable
local VS_GOOD_LO       = -800     -- reasonable sink-rate band, low (fpm)
local VS_GOOD_HI       = 50       -- reasonable sink-rate band, high (fpm)
local M2FT             = 3.280839895
local MS2KT            = 1.943844
local POPUP_DIST_M     = POPUP_DIST_FT / M2FT

--------------------------------------------------------------------------------
-- dataref
--------------------------------------------------------------------------------
dataref("RWT_lat",      "sim/flightmodel/position/latitude",      "readonly")
dataref("RWT_lon",      "sim/flightmodel/position/longitude",     "readonly")
dataref("RWT_hdg",      "sim/flightmodel/position/true_psi",      "readonly")
dataref("RWT_gs",       "sim/flightmodel/position/groundspeed",   "readonly")
dataref("RWT_onground", "sim/flightmodel/failures/onground_any",  "readonly")
dataref("RWT_agl",      "sim/flightmodel/position/y_agl",         "readonly")
dataref("RWT_vs",       "sim/flightmodel/position/vh_ind_fpm",    "readonly")
dataref("RWT_vso",      "sim/aircraft/view/acf_Vso",              "readonly")
dataref("RWT_time",     "sim/time/total_running_time_sec",        "readonly")

--------------------------------------------------------------------------------
-- State
--------------------------------------------------------------------------------
local index         = {}
local index_ready   = false
local show_hud      = true
local cur_apt       = nil        -- {icao,name,rwys={ {a=..,b=..}, {a=..,heli=true} }}
local last_off      = -1
local last_refresh  = 0
local prev_airborne = nil        -- airborne last frame? (debounce state machine)
local air_time      = 0          -- continuous airborne accumulated time (s)
local armed         = false      -- landing detection armed?
local last_t        = nil        -- sim time of previous frame (for dt)
local fresh_air     = nil        -- started airborne? (nil=uninitialized); first touchdown must be a landing
local ctx           = nil        -- current approach/landing session (trail, moving dot, landing info)
local show_time     = -1e9       -- time the panel appeared (sim running time)
local panel_x       = nil        -- panel bottom-left x (nil=uninitialized, set on first frame)
local panel_y       = nil
local is_dragging   = false
local drag_dx, drag_dy = 0, 0
local pinned        = false      -- pinned after drag (no longer auto-hides)

--------------------------------------------------------------------------------
-- Utilities
--------------------------------------------------------------------------------
local function split(s)
    local t = {}
    for w in string.gmatch(s, "%S+") do t[#t + 1] = w end
    return t
end

local function dist2(lat1, lon1, lat2, lon2)   -- deg^2, only for nearest comparison
    local dlat = lat2 - lat1
    local dlon = (lon2 - lon1) * math.cos(math.rad((lat1 + lat2) * 0.5))
    return dlat * dlat + dlon * dlon
end

local atan2 = math.atan2 or math.atan

local function range_bearing(lat1, lon1, lat2, lon2)  -- nm, deg(true)
    local R = 3440.065
    local p1, p2 = math.rad(lat1), math.rad(lat2)
    local dp = math.rad(lat2 - lat1)
    local dl = math.rad(lon2 - lon1)
    local a = math.sin(dp / 2) ^ 2 +
              math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ^ 2
    local d = 2 * R * math.asin(math.min(1, math.sqrt(a)))
    local y = math.sin(dl) * math.cos(p2)
    local x = math.cos(p1) * math.sin(p2) -
              math.sin(p1) * math.cos(p2) * math.cos(dl)
    return d, (math.deg(atan2(y, x)) + 360) % 360
end

local function angdiff(a, b)   -- 0..180
    local d = math.abs((a - b + 180) % 360 - 180)
    return d
end

-- Equirectangular projection: (lat,lon) relative to ref (lat0,lon0) -> (east,north) meters
local function project(lat, lon, lat0, lon0)
    local mlat = 111132.0
    local mlon = 111320.0 * math.cos(math.rad(lat0))
    return (lon - lon0) * mlon, (lat - lat0) * mlat
end

-- Project (lat,lon) into runway coords with appr as origin pointing to far:
-- returns along s (m, + toward far), right offset t (m, + to the right), runway length L
local function proj_rwy(lat, lon, appr, far)
    local fx, fy = project(far.lat, far.lon, appr.lat, appr.lon)
    local L = math.sqrt(fx * fx + fy * fy)
    if L < 1 then return 0, 0, 0 end
    local dxn, dyn = fx / L, fy / L
    local px, py = project(lat, lon, appr.lat, appr.lon)
    local s = px * dxn + py * dyn
    local cross = dxn * py - dyn * px
    return s, -cross, L
end

-- Reference approach speeds (kt): derive from the aircraft landing stall speed
-- (acf_Vso, available for every aircraft) when valid, else fall back to a fixed value.
local function ref_speeds()
    local vso = RWT_vso or 0
    local vref = (vso > 10) and (vso * 1.3) or VREF_FIXED
    return vref, vref + 5
end

local function file_size(path)
    local f = io.open(path, "rb")
    if not f then return -1 end
    local sz = f:seek("end"); f:close(); return sz
end

--------------------------------------------------------------------------------
-- Index: load cache / cold-scan build
--------------------------------------------------------------------------------
local function load_cache(expected_size)
    local f = io.open(CACHE, "r")
    if not f then return false end
    local header = f:read("l")
    local ok = header and header:match("^SIZE (%d+)$")
    if not ok or tonumber(ok) ~= expected_size then f:close(); return false end
    index = {}
    for line in f:lines() do
        local icao, lat, lon, off, name =
            line:match("^(%S+)|([%-%d%.]+)|([%-%d%.]+)|(%d+)|(.*)$")
        if icao then
            index[#index + 1] = { icao = icao, name = name,
                lat = tonumber(lat), lon = tonumber(lon), off = tonumber(off) }
        end
    end
    f:close(); return #index > 0
end

local function build_index(apt_size)
    local f = io.open(APT_DAT, "rb")
    if not f then logMsg("[RWT] cannot open apt.dat: " .. APT_DAT); return false end
    logMsg("[RWT] building runway index for the first time (a few seconds)...")
    index = {}
    local cur = nil
    local function flush() if cur and cur.lat then index[#index + 1] = cur end end
    local pos = f:seek()
    local line = f:read("l")
    while line do
        local c = line:byte(1)
        if c == 49 or c == 54 or c == 55 or c == 51 then
            local t = split(line); local code = t[1]
            if code == "1" or code == "16" or code == "17" then
                flush()
                cur = { icao = t[5] or "----", name = table.concat(t, " ", 6),
                        off = pos, lat = nil, lon = nil }
            elseif cur and not cur.lat then
                if code == "100" and t[11] then
                    cur.lat = tonumber(t[10]); cur.lon = tonumber(t[11])
                elseif code == "102" and t[4] then
                    cur.lat = tonumber(t[3]); cur.lon = tonumber(t[4])
                elseif code == "101" and t[6] then
                    cur.lat = tonumber(t[5]); cur.lon = tonumber(t[6])
                end
            end
        end
        pos = f:seek(); line = f:read("l")
    end
    flush(); f:close()
    local w = io.open(CACHE, "w")
    if w then
        w:write("SIZE " .. apt_size .. "\n")
        for _, a in ipairs(index) do
            w:write(string.format("%s|%.8f|%.8f|%d|%s\n",
                a.icao, a.lat, a.lon, a.off, a.name))
        end
        w:close()
    end
    logMsg(string.format("[RWT] index built: %d airports", #index))
    return #index > 0
end

local function ensure_index()
    local sz = file_size(APT_DAT)
    if sz < 0 then logMsg("[RWT] apt.dat not found, HUD disabled"); return end
    if load_cache(sz) then
        logMsg(string.format("[RWT] cache index loaded: %d airports", #index))
    else
        build_index(sz)
    end
    index_ready = (#index > 0)
end

--------------------------------------------------------------------------------
-- Parse a single airport block -> runway segments (paired ends)
--------------------------------------------------------------------------------
local function parse_airport(off)
    local f = io.open(APT_DAT, "rb")
    if not f then return nil end
    f:seek("set", off)
    local hdr = split(f:read("l") or "")
    local apt = { icao = hdr[5] or "----",
                  name = table.concat(hdr, " ", 6), rwys = {} }
    for line in f:lines() do
        local c = line:byte(1)
        if c == 49 or c == 54 or c == 55 then
            local t0 = split(line)
            if t0[1] == "1" or t0[1] == "16" or t0[1] == "17" then break end
        end
        if c == 57 and (line == "99" or line:match("^99%s")) then break end
        local t = split(line)
        if t[1] == "100" and t[21] then
            apt.rwys[#apt.rwys + 1] = {
                a = { num = t[9],  lat = tonumber(t[10]), lon = tonumber(t[11]),
                      disp = tonumber(t[12]) or 0 },
                b = { num = t[18], lat = tonumber(t[19]), lon = tonumber(t[20]),
                      disp = tonumber(t[21]) or 0 },
                width = tonumber(t[2]) or 45, land = true }
        elseif t[1] == "101" and t[9] then
            apt.rwys[#apt.rwys + 1] = {
                a = { num = t[4], lat = tonumber(t[5]), lon = tonumber(t[6]), disp = 0 },
                b = { num = t[7], lat = tonumber(t[8]), lon = tonumber(t[9]), disp = 0 },
                width = tonumber(t[2]) or 45, land = true }
        elseif t[1] == "102" and t[4] then
            apt.rwys[#apt.rwys + 1] = {
                a = { num = t[2], lat = tonumber(t[3]), lon = tonumber(t[4]), disp = 0 },
                heli = true }
        end
    end
    f:close()
    return apt
end

--------------------------------------------------------------------------------
-- Runtime: pick the nearest airport
--------------------------------------------------------------------------------
local function update_nearest()
    if not index_ready then return end
    local best, bestd2 = nil, math.huge
    for _, a in ipairs(index) do
        local d2 = dist2(RWT_lat, RWT_lon, a.lat, a.lon)
        if d2 < bestd2 then bestd2, best = d2, a end
    end
    if not best or math.sqrt(bestd2) * 60 > SELECT_RADIUS_NM then
        cur_apt, last_off = nil, -1; return
    end
    if best.off ~= last_off then
        cur_apt = parse_airport(best.off); last_off = best.off
    end
end

--------------------------------------------------------------------------------
-- Landing analysis: touchdown point vs runway geometry
--------------------------------------------------------------------------------
local function analyze_landing(tlat, tlon, hdg)
    if not cur_apt then return nil end
    -- 1) pick the land runway with min centerline perp distance, projection within bounds
    local best, bestperp = nil, math.huge
    for _, rw in ipairs(cur_apt.rwys) do
        if rw.land and rw.a and rw.b then
            local a, b = rw.a, rw.b
            local ax, ay = project(a.lat, a.lon, tlat, tlon)   -- origin at touchdown point
            local bx, by = project(b.lat, b.lon, tlat, tlon)
            local ux, uy = bx - ax, by - ay
            local L = math.sqrt(ux * ux + uy * uy)
            if L > 1 then
                local uxn, uyn = ux / L, uy / L
                local apx, apy = -ax, -ay                      -- A -> touchdown
                local along = apx * uxn + apy * uyn
                local perp  = math.abs(uxn * apy - uyn * apx)
                if along >= -END_TOL_M and along <= L + END_TOL_M
                   and perp < bestperp then
                    bestperp, best = perp, rw
                end
            end
        end
    end
    if not best then return nil end
    -- 2) decide landing direction (which end): heading closer to a->b or b->a
    local a, b = best.a, best.b
    local _, brgAB = range_bearing(a.lat, a.lon, b.lat, b.lon)
    local appr, far
    if angdiff(hdg, brgAB) <= 90 then appr, far = a, b else appr, far = b, a end
    -- 3) with landing threshold as origin, compute distance/offset along landing direction
    local fx, fy = project(far.lat, far.lon, appr.lat, appr.lon)
    local L = math.sqrt(fx * fx + fy * fy)
    local dxn, dyn = fx / L, fy / L
    local px, py = project(tlat, tlon, appr.lat, appr.lon)
    local along = px * dxn + py * dyn                 -- distance from threshold (along centerline)
    local cross = dxn * py - dyn * px                 -- signed perpendicular distance
    return {
        icao   = cur_apt.icao, aptname = cur_apt.name,
        rwy    = appr.num, opp = far.num,
        length = L,                                   -- full runway length (m)
        width  = best.width or 45,                    -- runway width (m)
        from_thr  = along,                            -- distance from threshold (m)
        from_disp = along - (appr.disp or 0),         -- distance from displaced threshold (m)
        disp      = appr.disp or 0,
        offset = math.abs(cross),                     -- centerline offset (m)
        lat_right = -cross,                           -- signed lateral offset (right positive)
        side   = (math.abs(cross) < 0.5) and "ON CL"
                 or ((cross > 0) and "LEFT" or "RIGHT"),  -- from the landing-direction view
        tlat = tlat, tlon = tlon, hdg = hdg,
        gs = RWT_gs,
    }
end

--------------------------------------------------------------------------------
-- Approach tracking: find the runway end the aircraft is lined up with
-- (heading aligned + near the extended centerline)
--------------------------------------------------------------------------------
local function find_approach(lat, lon, hdg)
    if not cur_apt then return nil end
    local best, bestscore = nil, nil
    for _, rw in ipairs(cur_apt.rwys) do
        if rw.land and rw.a and rw.b then
            for _, pr in ipairs({ { rw.a, rw.b }, { rw.b, rw.a } }) do
                local appr, far = pr[1], pr[2]
                local s, t, L = proj_rwy(lat, lon, appr, far)
                local _, brgAF = range_bearing(appr.lat, appr.lon, far.lat, far.lon)
                local align = angdiff(hdg, brgAF)
                if align <= APPROACH_ALIGN and math.abs(t) <= APPROACH_LAT_M
                   and s < L + END_TOL_M then
                    local score = align + math.abs(t) * 0.5
                    if not bestscore or score < bestscore then
                        bestscore = score
                        best = { appr = appr, far = far, length = L,
                                 width = rw.width or 45, disp = appr.disp or 0,
                                 rwy = appr.num, opp = far.num, s = s, t = t }
                    end
                end
            end
        end
    end
    return best
end

--------------------------------------------------------------------------------
-- Per-frame: nearest-airport refresh + approach tracking + touchdown detection
--------------------------------------------------------------------------------
function RWT_every_frame()
    local now = os.clock()
    if now - last_refresh >= REFRESH_SEC then
        last_refresh = now; update_nearest()
    end
    -- time step + arming (debounce)
    local dt = (last_t and (RWT_time - last_t)) or 0
    if dt < 0 then dt = 0 end
    last_t = RWT_time
    local airborne = RWT_onground < 0.5
    if fresh_air == nil then fresh_air = airborne end
    if airborne then air_time = air_time + dt else air_time = 0 end
    if RWT_agl > ARM_AGL_M or air_time >= AIRBORNE_ARM_SEC then armed = true end

    -- Dynamic approach: when conditions are met, pop up and lock the runway
    -- (vertical-speed gate rejects takeoff climb-out)
    if airborne and (armed or fresh_air) and cur_apt
       and RWT_vs < POPUP_MAX_VS_FPM
       and (ctx == nil or ctx.landed) then
        local ap = find_approach(RWT_lat, RWT_lon, RWT_hdg)
        if ap and ap.s >= -POPUP_DIST_M and ap.s < ap.length then
            ctx = { icao = cur_apt.icao, aptname = cur_apt.name,
                    rwy = ap.rwy, opp = ap.opp, length = ap.length, width = ap.width,
                    disp = ap.disp, appr = ap.appr, far = ap.far,
                    trail = {}, cur_s = ap.s, cur_t = ap.t,
                    landed = false, started = false }
        end
    end

    -- Live tracking (not landed yet): update position; start the trail only once
    -- the aircraft has actually crossed the threshold (s>=0) to keep the scale focused
    if ctx and not ctx.landed then
        local s, t = proj_rwy(RWT_lat, RWT_lon, ctx.appr, ctx.far)
        ctx.cur_s, ctx.cur_t = s, t
        if s >= 0 then
            ctx.started = true
            local tr = ctx.trail
            local lp = tr[#tr]
            if not lp or (s - lp.s) ^ 2 + (t - lp.t) ^ 2 >= TRAIL_MIN_M ^ 2 then
                tr[#tr + 1] = { s = s, t = t }
            end
        end
        if RWT_agl > ABANDON_AGL_M or s > ctx.length + 300 or math.abs(t) > 150 then
            ctx = nil                              -- go-around / low pass / fly-away -> dismiss
        end
    end

    -- Touchdown moment
    if prev_airborne and not airborne then
        if armed or fresh_air then
            if not cur_apt then update_nearest() end
            if ctx and not ctx.landed then         -- freeze the moving dot at touchdown, turn red
                local s, t = proj_rwy(RWT_lat, RWT_lon, ctx.appr, ctx.far)
                ctx.trail[#ctx.trail + 1] = { s = s, t = t }
                ctx.landed, ctx.started, ctx.td_s, ctx.td_t = true, true, s, t
                ctx.from_thr  = s
                ctx.from_disp = s - (ctx.disp or 0)
                ctx.offset    = math.abs(t)
                ctx.lat_right = t
                ctx.side = (math.abs(t) < 0.5) and "ON CL"
                           or ((t < 0) and "LEFT" or "RIGHT")
                ctx.gs = RWT_gs
                ctx.vs = RWT_vs
                ctx.agl = RWT_agl
                ctx.vref, ctx.vapp = ref_speeds()
                show_time, pinned = RWT_time, false
            elseif ctx == nil then                 -- fallback when no approach tracking (record directly)
                local r = analyze_landing(RWT_lat, RWT_lon, RWT_hdg)
                if r then
                    local vr, va = ref_speeds()
                    ctx = { icao = r.icao, aptname = r.aptname, rwy = r.rwy, opp = r.opp,
                            length = r.length, width = r.width, disp = r.disp,
                            trail = { { s = r.from_thr, t = r.lat_right } },
                            landed = true, started = true, td_s = r.from_thr, td_t = r.lat_right,
                            from_thr = r.from_thr, from_disp = r.from_disp,
                            offset = r.offset, lat_right = r.lat_right, side = r.side,
                            gs = r.gs, vs = RWT_vs, agl = RWT_agl, vref = vr, vapp = va }
                    show_time, pinned = RWT_time, false
                end
            end
        end
        armed = false
        fresh_air = false
    end
    prev_airborne = airborne
end

--------------------------------------------------------------------------------
-- Drawing: semi-transparent draggable panel; default top-left; appears on
-- approach/touchdown, auto-hides after 20s
--------------------------------------------------------------------------------
local PAD      = 14
local RW_PX    = 92           -- runway width mapped to pixels
local RUN_PX   = 300          -- vertical pixels along the runway
local PANEL_W  = 400
local PANEL_H  = 440

local function draw_dashed(x1, y1, x2, y2, dash, gap)
    local dx, dy = x2 - x1, y2 - y1
    local len = math.sqrt(dx * dx + dy * dy)
    if len < 1 then return end
    local ux, uy = dx / len, dy / len
    local s = 0
    while s < len do
        local e = math.min(s + dash, len)
        graphics.draw_line(x1 + ux * s, y1 + uy * s, x1 + ux * e, y1 + uy * e)
        s = e + gap
    end
end

-- AGL -> indicator color: <=10ft green; above that red/yellow ramp (10ft yellow -> >=HIGH red)
local function agl_color(ft)
    if ft <= 10 then return 0.20, 0.80, 0.25 end        -- green
    local HIGH = 200
    local k = math.min(1, (ft - 10) / (HIGH - 10))      -- 10->0(yellow) HIGH->1(red)
    return 1.0, 0.85 + (0.25 - 0.85) * k, 0.10 + (0.20 - 0.10) * k
end

-- Speed color: red if too slow or too fast vs the Vref/Vapp band, else green
-- (low bound Vref-10 allows the normal speed bleed during the flare)
local function spd_color(gs_kt, vref, vapp)
    if gs_kt < vref - 10 or gs_kt > vapp + 10 then return 0.85, 0.20, 0.20 end
    return 0.20, 0.80, 0.25
end

-- Vertical-speed color: red outside the reasonable sink band, else green
local function vs_color(vs)
    if vs < VS_GOOD_LO or vs > VS_GOOD_HI then return 0.85, 0.20, 0.20 end
    return 0.20, 0.80, 0.25
end

-- Whether the panel should currently be shown
local function panel_visible()
    if not (show_hud and index_ready and ctx ~= nil) then return false end
    if not ctx.landed then return true end         -- during approach tracking: always show
    if pinned then return true end                 -- pinned after drag
    return (RWT_time - show_time) < SHOW_SEC
end

-- Compute the default position on first show: top-left, flush with the window edge
local function ensure_pos()
    if panel_x and panel_y then return end
    local sh = SCREEN_HIGHT or 800
    local m  = 10
    panel_x = m
    panel_y = sh - PANEL_H - m         -- flush to the top
    if panel_y < m then panel_y = m end
end

local function draw_diagram(C, px, py)
    local halfw = (C.width or 45) * 0.5
    -- dynamic window: include threshold(0), displaced threshold, current/touchdown point, whole trail
    local lo, hi = 0, 600
    local function inc(s) if s < lo then lo = s end; if s > hi then hi = s end end
    inc(C.disp or 0)
    local dotS = C.landed and C.td_s or (C.started and C.cur_s) or nil
    if dotS then inc(dotS) end
    for _, p in ipairs(C.trail) do inc(p.s) end
    local s_lo, s_hi = lo - 50, hi + 80
    if s_hi - s_lo < 300 then s_hi = s_lo + 300 end
    local span = s_hi - s_lo
    local base = py + PAD + 16
    local top  = base + RUN_PX
    local cx   = px + PAD + 120

    local function sx(t) return cx + (t / halfw) * (RW_PX * 0.5) end
    local function sy(s) return base + (s - s_lo) / span * RUN_PX end
    local function cxp(x) return math.max(px + PAD, math.min(px + PANEL_W - PAD, x)) end
    local function cyp(y) return math.max(base, math.min(top, y)) end

    local surf_lo = math.max(s_lo, 0)
    local surf_hi = math.min(s_hi, C.length)
    if surf_hi > surf_lo then
        graphics.set_color(0.16, 0.16, 0.18, 0.85)
        graphics.draw_rectangle(cx - RW_PX * 0.5, sy(surf_lo),
                                cx + RW_PX * 0.5, sy(surf_hi))
        graphics.set_width(2); graphics.set_color(1, 1, 1, 0.9)
        graphics.draw_line(cx - RW_PX * 0.5, sy(surf_lo), cx - RW_PX * 0.5, sy(surf_hi))
        graphics.draw_line(cx + RW_PX * 0.5, sy(surf_lo), cx + RW_PX * 0.5, sy(surf_hi))
    end
    -- threshold bar + runway number
    if s_lo <= 0 and s_hi >= 0 then
        graphics.set_width(5); graphics.set_color(1, 1, 1, 0.95)
        graphics.draw_line(cx - RW_PX * 0.5, sy(0), cx + RW_PX * 0.5, sy(0))
        draw_string_Helvetica_18(cx - 14, sy(0) - 18, C.rwy)
    end
    -- runway end
    if s_hi >= C.length and s_lo <= C.length then
        graphics.set_width(3); graphics.set_color(0.7, 0.7, 0.7, 0.9)
        graphics.draw_line(cx - RW_PX * 0.5, sy(C.length), cx + RW_PX * 0.5, sy(C.length))
    end
    -- displaced threshold (orange dashed)
    local thr = C.disp or 0
    if thr > 0 and thr >= s_lo and thr <= s_hi then
        graphics.set_width(2); graphics.set_color(1.0, 0.6, 0.1, 0.9)
        draw_dashed(cx - RW_PX * 0.5, sy(thr), cx + RW_PX * 0.5, sy(thr), 8, 6)
        draw_string_Helvetica_18(cx + RW_PX * 0.5 + 6, sy(thr) - 7, "DT")
    end
    -- centerline: real markings 120ft stripe / 80ft gap
    local ppm = RUN_PX / span
    graphics.set_width(2); graphics.set_color(1, 1, 1, 0.9)
    draw_dashed(cx, sy(surf_lo), cx, sy(surf_hi), 36.576 * ppm, 24.384 * ppm)
    -- touchdown-zone bars
    graphics.set_width(3); graphics.set_color(1, 1, 1, 0.85)
    for _, ds in ipairs({ 150, 300, 450, 600 }) do
        local s = thr + ds
        if s > surf_lo and s < surf_hi then
            local off = halfw * 0.30
            graphics.draw_rectangle(sx(-off) - 8, sy(s) - 1, sx(-off) + 8, sy(s) + 1)
            graphics.draw_rectangle(sx( off) - 8, sy(s) - 1, sx( off) + 8, sy(s) + 1)
        end
    end
    -- aiming point (big white blocks)
    local aim = thr + 300
    if aim > surf_lo and aim < surf_hi then
        local off = halfw * 0.30
        graphics.set_color(1, 1, 1, 0.85)
        graphics.draw_rectangle(sx(-off) - 7, sy(aim) - 15, sx(-off) + 7, sy(aim) + 15)
        graphics.draw_rectangle(sx( off) - 7, sy(aim) - 15, sx( off) + 7, sy(aim) + 15)
    end
    -- trail (thin cyan line)
    graphics.set_width(1); graphics.set_color(0.4, 0.9, 1.0, 0.85)
    for i = 2, #C.trail do
        local p0, p1 = C.trail[i - 1], C.trail[i]
        graphics.draw_line(cxp(sx(p0.t)), cyp(sy(p0.s)),
                           cxp(sx(p1.t)), cyp(sy(p1.s)))
    end
    -- current / touchdown dot (only after crossing the threshold, or once landed)
    local ds = C.landed and C.td_s or (C.started and C.cur_s)
    local dt = C.landed and C.td_t or (C.started and C.cur_t)
    if ds then
        local dx, dy = cxp(sx(dt)), cyp(sy(ds))
        if C.landed then
            graphics.set_color(1.0, 0.2, 0.2, 1.0)        -- touched down: red
            graphics.draw_filled_circle(dx, dy, 7)
            graphics.set_width(2); graphics.set_color(1, 1, 1, 1)
            graphics.draw_circle(dx, dy, 10, 2)
        else
            graphics.set_color(0.2, 1.0, 0.85, 1.0)       -- in flight: cyan
            graphics.draw_filled_circle(dx, dy, 6)
            graphics.set_width(2); graphics.set_color(1, 1, 1, 0.9)
            graphics.draw_circle(dx, dy, 9, 2)
        end
    end

    -- Right-side info boxes: AGL / GS / V/S (equal horizontal boxes), live; freeze at touchdown
    local aglft = (C.landed and C.agl or RWT_agl) * M2FT
    local gs_kt = (C.landed and C.gs or RWT_gs) * MS2KT
    local vs    = C.landed and C.vs or RWT_vs
    local vref  = C.landed and C.vref
    local vapp  = C.landed and C.vapp
    if not vref then vref, vapp = ref_speeds() end
    local mbx1, mbx2 = cx + RW_PX * 0.5 + 14, px + PANEL_W - PAD
    local mh, mgap = 32, 8
    local total = mh * 3 + mgap * 2
    local colTop = (base + top) * 0.5 + total * 0.5
    local ar, ag, ab = agl_color(aglft)
    local sr, sg, sb = spd_color(gs_kt, vref, vapp)
    local wr, wg, wb = vs_color(vs)
    local rows = {
        { txt = string.format("AGL %d ft",   math.floor(aglft + 0.5)), r = ar, g = ag, b = ab },
        { txt = string.format("GS  %d kt",   math.floor(gs_kt + 0.5)), r = sr, g = sg, b = sb },
        { txt = string.format("V/S %+d fpm", math.floor(vs + 0.5)),    r = wr, g = wg, b = wb },
    }
    for i, row in ipairs(rows) do
        local y2 = colTop - (i - 1) * (mh + mgap)
        local y1 = y2 - mh
        graphics.set_color(row.r, row.g, row.b, 0.82)
        graphics.draw_rectangle(mbx1, y1, mbx2, y2)
        graphics.set_width(1); graphics.set_color(1, 1, 1, 0.3)
        graphics.draw_line(mbx1, y1, mbx2, y1); graphics.draw_line(mbx1, y2, mbx2, y2)
        graphics.draw_line(mbx1, y1, mbx1, y2); graphics.draw_line(mbx2, y1, mbx2, y2)
        graphics.set_color(0.08, 0.08, 0.08, 1)
        draw_string_Helvetica_18(mbx1 + 10, (y1 + y2) * 0.5 - 7, row.txt)
    end
    -- Vref / Vapp: small static reference caption below the boxes
    graphics.set_color(0.78, 0.83, 0.90, 0.95)
    draw_string_Helvetica_12(mbx1 + 2, colTop - total - 15,
        string.format("Vref %d   Vapp %d kt", math.floor(vref + 0.5), math.floor(vapp + 0.5)))
end

function RWT_draw()
    if not panel_visible() then return end
    ensure_pos()
    local px, py = panel_x, panel_y
    local C = ctx

    -- semi-transparent background + border
    graphics.set_color(0.05, 0.06, 0.08, 0.55)
    graphics.draw_rectangle(px, py, px + PANEL_W, py + PANEL_H)
    graphics.set_width(1); graphics.set_color(1, 1, 1, 0.25)
    graphics.draw_line(px, py, px + PANEL_W, py)
    graphics.draw_line(px, py + PANEL_H, px + PANEL_W, py + PANEL_H)
    graphics.draw_line(px, py, px, py + PANEL_H)
    graphics.draw_line(px + PANEL_W, py, px + PANEL_W, py + PANEL_H)
    -- top title bar (drag area)
    graphics.set_color(1, 1, 1, 0.10)
    graphics.draw_rectangle(px, py + PANEL_H - 24, px + PANEL_W, py + PANEL_H)
    graphics.set_color(0.8, 0.85, 0.9, 0.9)
    local title
    if C.landed then
        local tag = pinned and "[pinned]"
                    or string.format("%ds", math.ceil(SHOW_SEC - (RWT_time - show_time)))
        title = string.format("RUNWAY TOUCHDOWN   %s", tag)
    else
        title = "RUNWAY APPROACH   live"
    end
    draw_string_Helvetica_18(px + PAD, py + PANEL_H - 18, title)

    -- diagram (with trail, moving/touchdown dot, AGL bar, speed column)
    draw_diagram(C, px, py)

    -- text info
    if C.landed then
        graphics.set_color(1.0, 0.85, 0.2, 1.0)
        draw_string_Helvetica_18(px + PAD, py + 402,
            string.format("LANDING   %s   RWY %s/%s", C.icao, C.rwy, C.opp))
        graphics.set_color(1, 1, 1, 0.95)
        draw_string_Helvetica_18(px + PAD, py + 382, string.format(
            "len %.0f m (%.0f ft)   width %.0f m",
            C.length, C.length * M2FT, C.width))
        draw_string_Helvetica_18(px + PAD, py + 362, string.format(
            "from thr %.0f m (%.0f ft)%s",
            C.from_thr, C.from_thr * M2FT,
            C.disp > 0 and string.format("   from DT %.0f m", C.from_disp) or ""))
        draw_string_Helvetica_18(px + PAD, py + 342, string.format(
            "offset %.1f m (%.1f ft)  %s",
            C.offset, C.offset * M2FT, C.side))
    else
        graphics.set_color(0.2, 1.0, 0.85, 1.0)
        draw_string_Helvetica_18(px + PAD, py + 402,
            string.format("APPROACH   %s   RWY %s/%s", C.icao, C.rwy, C.opp))
        graphics.set_color(1, 1, 1, 0.95)
        draw_string_Helvetica_18(px + PAD, py + 382, string.format(
            "len %.0f m (%.0f ft)   width %.0f m",
            C.length, C.length * M2FT, C.width))
        local s = C.cur_s or 0
        local lbl = (s < 0) and string.format("to threshold %.0f m (%.0f ft)", -s, -s * M2FT)
                    or string.format("past threshold %.0f m (%.0f ft)", s, s * M2FT)
        draw_string_Helvetica_18(px + PAD, py + 362, lbl)
        local t = C.cur_t or 0
        local side = (math.abs(t) < 0.5) and "ON CL" or ((t < 0) and "LEFT" or "RIGHT")
        draw_string_Helvetica_18(px + PAD, py + 342, string.format(
            "offset %.1f m (%.1f ft)  %s", math.abs(t), math.abs(t) * M2FT, side))
    end
end

-- Mouse dragging (global function; closure accesses script locals)
function RWT_mouse()
    if not panel_visible() then is_dragging = false; return end
    ensure_pos()
    local inside = MOUSE_X >= panel_x and MOUSE_X <= panel_x + PANEL_W
               and MOUSE_Y >= panel_y and MOUSE_Y <= panel_y + PANEL_H
    if MOUSE_STATUS == "down" and inside then
        is_dragging = true
        pinned = true                      -- pinned after drag, no longer auto-hides
        drag_dx = MOUSE_X - panel_x
        drag_dy = MOUSE_Y - panel_y
        RESUME_MOUSE_CLICK = true
    elseif MOUSE_STATUS == "drag" and is_dragging then
        panel_x = MOUSE_X - drag_dx
        panel_y = MOUSE_Y - drag_dy
        RESUME_MOUSE_CLICK = true
    elseif MOUSE_STATUS == "up" and is_dragging then
        is_dragging = false
        RESUME_MOUSE_CLICK = true
    end
end

--------------------------------------------------------------------------------
-- Registration
--------------------------------------------------------------------------------
ensure_index()
do_every_frame("RWT_every_frame()")
do_every_draw("RWT_draw()")
do_on_mouse_click("RWT_mouse()")

create_command("FlyWithLua/RWT/toggle", "Toggle Runway HUD",
    "show_hud = not show_hud", "", "")
create_command("FlyWithLua/RWT/show_last", "Re-show last touchdown (20s)",
    "if ctx then show_time = RWT_time end", "", "")
create_command("FlyWithLua/RWT/clear_landing", "Clear current panel",
    "ctx = nil", "", "")
add_macro("Runway HUD: toggle", "show_hud = true", "show_hud = false", "activate")

logMsg("[RWT] Runway Approach+Touchdown Analyzer (live track) loaded")
