# French and Italian Alps weather archive

Four private collectors, no API or ports. On the NUC use the main checkout
after synchronizing it with origin/main. Create the empty directory with
`install -d -m 0750 /srv/data/maps/snowpack` as uid 1000, then run
`docker compose config -q && docker compose up -d --force-recreate` here.
Check `docker compose logs --tail 30`, `docker compose ps`, and the *.ok
markers in the archive. Run `python3 -m unittest` locally before changes.

* Météo-France hourly observations for departments 01, 04, 05, 06, 26, 38, 73, 74, 83 and 84 every six hours and
  mountain observations twice daily, filtered to 43.1–46.7 N, 4.8–8.6 E.
  Historical files refresh monthly. Monthly gzip CSV uses semicolons and
  keeps source units, station IDs, UTC times, blanks and quality flags.
  [Hourly](https://www.data.gouv.fr/datasets/donnees-climatologiques-de-base-horaires)
  and [snow](https://www.data.gouv.fr/datasets/archive-reseau-nivo-meteorologique).
* [ARPA Piemonte](https://www.arpa.piemonte.it/rischi_naturali/data/tr/sensors.geojson)
  hourly polling of Colle Lombarda, Diga del Chiotas and San Bernolfo.
  Monthly gzip GeoJSON merges short rolling feeds by original timestamp,
  keeping sensor flags. Check local time conventions before joining UTC data.
* [Open-Meteo](https://open-meteo.com/) Météo-France AROME France forecasts
  for Mercière, Lombarde and Orgials every six hours. Each gzip JSON captures
  48 UTC hours, units and model coordinates. Filename is retrieval hour,
  not issuance time. No observations are inferred from forecasts.

Workers check for due or failed sources every ten minutes. Source-specific
periods control the fetch frequency; a restart therefore does not defer a
nearly due hourly feed by another full hour.

French observation archives start in January 1996; Italian observations retain five years by calendar month. Forecasts retain 90 days.
No duplication of radar or BERA. Writers serialize quota checks, replacement and pruning using flock. App-level
5,000,000,000-byte budget includes the replacement file while staging.
Writes pause with less than 10 GiB available after the proposed write.
Expired files are removed each cycle. Missing reports are unknown, not zero.

If unhealthy, inspect FAILED lines and free space. Each failed source retries
on the next hourly cycle. Markers contain collection time and last source
month or time. Health indicates successful collection, not complete stations.
To stop or roll back, use `docker compose down` here and leave data intact.
Restore a reviewed revision via Git before recreating the service.

## Regional data

* The france worker downloads the remaining departmental files. The archive
  worker handles 06, French mountain reports and the original Isola series.
  Previous five-year blocks are loaded after the latest files.
* The italy worker samples hourly. [ARPA Piemonte](https://www.arpa.piemonte.it/)
  snow stations above 800 m include wind where available. Missing sensors
  are logged and less than 80% availability fails the group.
  [Lombardy](https://dati.lombardia.it/) uses the latest published readings
  at 800 m or above. [Open Data Hub](https://mobility.api.opendatahub.com/)
  covers South Tyrol and Trentino. [METAR](https://aviationweather.gov/)
  adds airports, not mountain snow measurements. Monthly Italian snapshots
  use UTC retrieval keys and native measurement times. No inferred history.
* The grid worker subsets [Open-Meteo AWS](https://github.com/open-meteo/open-data)
  AROME France (Météo-France via Open-Meteo, CC BY 4.0) every six hours.
  Read grid-*.npz with NumPy. Divide each field by its _scale, masking
  -32768 first. Latitude, longitude and terrain elevation index axis zero.
  utc_hours is hours since epoch. model_run is the catalogue run time in
  seconds. Rolling model files may overlap cycles. The Alpine envelope
  includes nearby foreign and lowland cells. Horizontal spacing is about
  5 km. Forecasts include 36 to 48 hours according to upstream availability.
  The transient OM file lives in a bounded RAM mount.
  Forecasts also contain low, middle and high cloud cover and temperature
  and geopotential height at 1000, 925, 850, 700, 600 and 500 hPa. Pressure
  levels below the model terrain can be extrapolated and must be excluded
  before estimating freezing levels. Older snapshots do not contain these
  fields. A measured 42-hour snapshot uses 4.2 MB; 90 days at four snapshots
  per day would use about 1.5 GB before other archive data.
* Start with docker compose up -d --build archive france italy grid.
  Verify current *.ok files before switching the watchdog. Stop all four
  workers before returning to a version without locking.

## Critical Kuma alert

From this directory on the NUC run `bash provision.sh`, then
`docker compose up -d --force-recreate watchdog` and
`bash provision.sh --verify`. The existing local Kuma provisioner binds
the private Push monitor to the existing Telegram notification. The age
encrypted token is installed outside Git and mounted read-only. Recreate
the watchdog after reprovisioning. Do not copy the Push URL into logs.

The independent watchdog checks every three minutes. A missing success
marker or age above 80 minutes (cycle and ARPA), seven hours (hourly
archive and forecast) or thirteen hours (nivo) sends DOWN. ARPA source
timestamps and forecast horizon are checked separately. French station
report completeness is not inferred from download success. Regional Italian groups have 100 minutes, French departments 450 minutes and the grid seven hours. A silent
watchdog times out in Kuma after ten minutes. Inspect both service logs
and disk space before restarting. Pause this monitor before planned
maintenance or removing the stack, then resume after checking recovery.

French markers also record the newest observation timestamp in the selected
geographic area. The watchdog reports stale observations after 48 hours for
departmental hourly files or 72 hours for mountain reports. This group-level
check does not guarantee that every station or parameter is current. Existing
two-field French markers need the source timestamp backfilled from the archived
monthly files before starting this watchdog version. After updating the source
files, run `python3 backfill_source_times.py /srv/data/maps/snowpack` before
recreating the French collectors and watchdog. It retains the original fetch
timestamps and does not change the archived observations.

### Additional hourly Italian feeds

* [Aosta Valley](https://cf.regione.vda.it/it/mappa-dati-stazioni-periferiche)
  provides the current map values for temperature, hourly precipitation,
  snow and wind. Archive time is retrieval time, not an observation time.
* [ARPAV](https://meteo.arpa.veneto.it/meteo/dati_meteo/xml/stazioni_neve.xml)
  provides latest sensor values from the Veneto snow network with native
  standard-time timestamps, sensor codes and units.
* [OSMER](https://www.osmer.fvg.it/stazioni.php) Friuli Venezia Giulia
  current station table retains the original columns in order (station,
  CET time, sky, rain mm, air °C, RH %, wind direction, speed and maximum
  km/h, pressure hPa, radiation kJ/m², sea °C and snow cm). Missing entries
  are not zero. Layout changes or too few rows fail the group.

## French historical consolidation

The optional one-shot `history` profile streams the official Météo-France
hourly departmental blocks and the yearly mountain archive back to January
1996, the beginning of the public nivo-meteorological archive. It uses the same geographic
envelope, source columns, UTC timestamps, blank values and quality flags as the
recurring collectors. It preserves each provider record without filling gaps or
claiming that `INFRAR` is a measured downward longwave flux. Before it is used
in a model, check station availability, the instrument and the direction of the
flux. Hourly files from 2020 onward and recent mountain years are subsequently
refreshed by the existing workers.

Run the profile from the versioned main checkout only after the updated
collector is deployed:

```sh
docker compose --profile history run --rm history
```

The worker checks the full compressed response, rejects malformed records,
never replaces a month with fewer lines, serializes every replacement under the
shared lock, and records one `history-*.ok` marker only after a complete block.
Re-running resumes the remaining blocks; append `--refresh` after `history` to
refresh completed blocks. The worker is not started with normal `compose up`.
If the archive plus a staged historical month would exceed 2.8 GB, it stops
without deleting data, leaving at least 2.2 GB of the 5 GB budget for continuing
collectors and forecast growth. Check disk space, marker counts and worker
logs before resuming. The daily collection watchdog does not monitor a
completed one-shot backfill.
