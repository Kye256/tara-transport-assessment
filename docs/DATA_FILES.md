# Local data files for road search and equity

The app reads the road network and the facility data for equity from files
under `data/`. They are **not in this repository** and must not be committed:
they come from government or OpenStreetMap sources whose terms do not clearly
allow redistribution under this repository's licence. `.gitignore` keeps them
out, and the `tracked-files` guard (`tools/tracked_files.py`) fails any push
that tracks them.

Without them the app does not start: road search raises
`data file missing: data/uganda_roads_unra.geojson`, and selecting a road
reports `Facility data unavailable: data file missing: <path>`. There is no
fallback to other files.

## Files the app needs

| File (under `data/`) | Used by | How it is made | Source | Licence status |
|---|---|---|---|---|
| `uganda_roads_unra.geojson` | `skills/road_database.py` (road dropdown, agent road search) | Supplied file; no build script in this repo yet | Uganda National Roads Authority (UNRA) national road network, 883 links | Unclear. No open licence found. Treat as not redistributable until UNRA confirms terms. |
| `uganda_health_facilities.geojson` | `skills/osm_facilities.py` (equity, map) | `scripts/prepare_facilities.py` | OpenStreetMap POIs via the Geofabrik Uganda free shapefile (2026-03-31 extract) | OSM data is under the ODbL 1.0. Redistribution is allowed with attribution, but a derived database must stay under the ODbL (share-alike), which does not fit this repository's licence, so it is kept out. |
| `uganda_schools.geojson` | `skills/osm_facilities.py` | `scripts/prepare_facilities.py` | as above | as above (ODbL) |
| `uganda_water_points.geojson` | `skills/osm_facilities.py` | `scripts/prepare_facilities.py` | as above | as above (ODbL) |
| `uganda_markets.geojson` | `skills/osm_facilities.py` | `scripts/prepare_facilities.py` | Uganda Bureau of Statistics (UBOS) Trading Centres, 2018 | Unclear. Public access, but no licence text found. Treat as not redistributable. |

## Inputs to the build script

`scripts/prepare_facilities.py` (needs `geopandas`) reads:

- `data/uganda-260331-free.shp/gis_osm_pois_free_1.shp`: the Geofabrik Uganda
  free shapefile, unzipped into that folder (https://download.geofabrik.de/africa/uganda.html).
  A newer extract works if the folder name in the script is changed.
- `data/GoU_Data/ShapeFiles/2018/Settlements/Trading_Centres_UBOS.shp`: from the
  Government of Uganda data pack (`data/GoU_Data/`), also kept out of the repo.

Run `python scripts/prepare_facilities.py` once; it writes the four facility files.

## Not needed

`data/subcounty_population.json` and `data/kontur_uganda_population.gpkg`
belonged to a population pipeline that is not merged: population-based equity
is deferred pending a verified methodology. They stay ignored.

## Later generalisation

All paths and sources above are Uganda-only and hard-coded in the modules. For
other countries the road source, facility sources and file paths should move
to per-country configuration, with the licence of each source recorded there.

## References

- OpenStreetMap copyright and licence (ODbL 1.0): https://www.openstreetmap.org/copyright
- ODbL 1.0 text (share-alike, section 4.4): https://opendatacommons.org/licenses/odbl/1-0/
- Geofabrik free shapefiles: https://www.geofabrik.de/data/shapefiles.html
- UBOS commercial facilities layer on HDX (access "Public", no licence stated): https://geo.btaa.org/catalog/e8a32105-5c31-4115-b723-b0d021deb6c8
