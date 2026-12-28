# WeisAir

A static X-Plane 12 site with a home page, flight log, and knowledge base. The
flight log reads `data/FlightLog1.0.csv`; the site can be hosted on any static
web host.

Use the filter above the flight table to show all flights, route flights
(different departure and arrival airports), or traffic circuit flights (the
same departure and arrival airport). The summary statistics continue to cover
all logged flights.

## Run locally

From this directory, start a local web server:

```sh
python3 -m http.server 8000
```

Open <http://localhost:8000>. The page uses `fetch()` to load the CSV, so it
must be served over HTTP rather than opened directly as a `file://` URL.

The debrief watcher copies the latest X-Plane flight log into the `data`
directory whenever the source log changes. It also publishes flight screenshots
from each `flights/<flight>/capture` folder to `data/photos` and writes a static
gallery index. Screenshots are resized to a maximum 1920-pixel edge and
converted to WebP (quality 84); Pillow must be available to the Python
interpreter used by the debrief script. The settings are in
`sync_webapp_photos.py`.

The watcher also publishes each flight's interactive gnuplot HTML, required
local assets, and PNG fallback from `flights/<flight>/data` to
`data/statistics`. The Statistics button displays the interactive plot in the
dashboard panel when available, otherwise it displays the PNG.

Flight KML files from `flights/<flight>/geo` are copied to `data/flight-paths`
with a static manifest. The Flight Path button loads the complete KML into an
interactive CesiumJS 3D globe, including its recorded altitude, waypoint
balloons, and ExtendedData. Google Earth itself cannot currently be embedded:
its browser API is discontinued. CesiumJS is used here as a static-hostable
KML-capable alternative. Drag to orbit, Ctrl-drag to tilt, and click a
waypoint to inspect its details. The globe library is loaded from the Cesium
CDN and imagery from Esri World Imagery, so the 3D view requires an internet
connection; the local track view remains available if the globe cannot load.
Flight altitude comes from the KML coordinates and waypoint metadata; no
separate terrain-elevation service is configured.

The debrief watcher also runs
`../ApproachRunwayProfileExporter/map_flightdata_to_runway_profile.py` against
each completed flight's copied telemetry CSV. Landing profile PNGs and
runway-relative approach data are written under
`landings/<destination ICAO>` and published to `data/landings`. When wind
telemetry is present, its speed and direction are included per sample so the
runway wind indicator is populated automatically for new flights. The Landing
Analysis page maps destination airports from the flight log; select an airport
and runway, then choose flights to compare their altitude and lateral approach
tracks in the interactive chart. Use the runway-overlay checkbox to show or
hide runway markings in the lateral chart. The real runway profile is shown by
default; uncheck its option to use a flat runway reference. Choose a 1, 2, or
3 NM approach window above the chart. Use the slider below it to scrub the
selected aircraft markers from the start of the approach window to touchdown.
The metrics beside the chart follow the slider and show altitude, indicated
airspeed, vertical speed, true heading, and current approach angle for each
selected flight. The altitude plot includes a 3-degree reference glide path
that crosses 50 feet above the runway threshold; the lower aircraft markers
rotate relative to the runway heading to show heading corrections. Wind
direction is shown beside the chart as an arrow relative to a runway marker,
with its direction, speed, and runway-relative angle; it follows the selected
aircraft position. If terrain elevation extraction fails but airport runway
metadata is available, landing analysis uses a flat runway reference and
disables the real-profile option for those records.
Generated profile images remain available below the chart. The mapper and
webapp publication results are recorded in `LinuxXPDebrief.log`.

The debrief watcher and update script publish `data/flight-folders.json` from
folders present under `flights`. The Photos, Flight Path, and Statistics
buttons appear only for log entries that match one of those folders. Older log
entries without a corresponding folder remain visible in the table and on the
map, without those buttons.

Open a gallery image to view it enlarged. Use the viewer's previous/next
buttons or the left/right arrow keys to browse that flight's screenshots; the
gallery wraps from the last image to the first and vice versa.

For a manual refresh after changing debrief data outside the watcher, run
`python3 ../batch_scripts/LinuxXPDebrief/update_webapp.py` from this directory. It updates
`data/FlightLog1.0.csv` only when its contents differ, then runs the screenshot,
statistics, flight-path, and landing-analysis publishers.

## Host online

Upload the contents of this directory, including `data/FlightLog1.0.csv`,
`data/flight-folders.json`, `data/airports.json`, `data/world-land.json`,
`data/photos`, `data/statistics`, `data/flight-paths`, and `data/landings`, to
your static hosting space. Keep the `data` and `custom_assets` directories
alongside `index.html`.

To upload the current local site over SFTP, configure an SSH alias in
`~/.ssh/config` with the SFTP hostname, account name, and private-key path, then
for example:

```sshconfig
Host strato-weisair
    HostName your-sftp-hostname-from-Strato
    User your-sftp-username
    IdentityFile ~/.ssh/weisair_strato
    IdentitiesOnly yes
```

It uses OpenSSH, so credentials stay outside the script: configure an SSH alias and key in ~/.ssh/config, and use ssh-agent for a passphrase-protected key. It keeps normal host-key checks enabled, supports a dry run, and does not delete remote files.

The dry run and batch-generation checks passed; Pylance reported no syntax errors or diagnostics. Before a real upload, replace the example SSH and remote-directory values with the details from Strato.

Replace the example values with the connection details from your hosting
account. Then run from this directory:

```sh
python3 ../batch_scripts/LinuxXPDebrief/deploy_webapp.py strato-weisair public_html/weisair --dry-run
python3 ../batch_scripts/LinuxXPDebrief/deploy_webapp.py strato-weisair public_html/weisair
```

Replace the example remote directory with the web root from your hosting
account. The script uses the system OpenSSH `sftp` client, uploads without
deleting remote-only files, and uses the normal SSH host-key checks.
For key authentication, generate a dedicated key with
`ssh-keygen -t ed25519 -f ~/.ssh/weisair_strato`, configure the alias to use it,
and register its public key with the host if the hosting account supports
SSH-key authentication. Keep the private key local; use `ssh-agent` to unlock a
passphrase-protected key. Before the first deployment, connect with `ssh
strato-weisair` and verify the host fingerprint against information from your
provider. The script uses batch mode and will not fall back to password
authentication; if your Strato account only supports passwords, check with
Strato whether SSH-key authentication can be enabled.

The map uses Natural Earth's public-domain 1:50m land dataset in
`data/world-land.json` for detailed coastlines, with the existing color palette
and no map-tile service. Select a flight row to fit its route; use the map's
Fit flight and Reset controls, mouse wheel to zoom, or drag to pan. Airport
coordinates are loaded from `data/airports.json`, a local lookup generated from
the daily [OurAirports open-data export](https://github.com/davidmegginson/ourairports-data)
using its `icao_code` values. The dataset is distributed under the
[Unlicense](https://github.com/davidmegginson/ourairports-data/blob/main/LICENSE).
The lookup includes the retired VHHX location from the previous site data.
Refresh the lookup from the upstream export when you want newer airport data;
the export is a community-maintained airport list and is not a guarantee of
every current or historical ICAO assignment. Markers and labels stay compact
as you zoom in, and flight paths use flatter curves.
