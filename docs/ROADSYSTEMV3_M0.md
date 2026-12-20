# Hyper-Realistic Roads System v3 — Milestone 0 Investigation

Repository: `BeamNG.Earth 11.4 Extra Realism` (fork tree, HEAD `f7e37c444` = merge of `v1.11.4-beta` into
`extra-realism-1.14`).

## 1. What already exists

### 1.1 Road planning and tile build (`server/roads.py`)
- `road_specs()` (around line 3860) turns Overture/OSM features into `Spec` records
  (`width, kind, urban, cls, oneway, walk, dir, kmh, gap, median, lanes, surf, link, sides, parking, mountain,
  france, state, street`).
- `build_tile()` (around line 15306) produces one tile's road geometry: carriageway chunks, sidewalks, gutters,
  markings, wear, puddles, bridges, props. Markings/sidewalk polylines come from `extras()` (line 6672).
- `extra()` draws centre/lane/edge lines through `markings.style(country, lon)`, the roadmarking profile
  (`roadmarkings.for_road`), dashed lines through `markings.dashes()` (native `earthfast.dash_pieces`), and handles
  sidewalks/gutters via `europewalks` street-edge profiles.
- `line_country` (line 15593) is the country whose marking style the tile uses; `country` is resolved through
  `europewalks.country_for` / `navgraph.country_at` / `germany.effective_country`.
- Fork constants `UK_KERB`, `UK_PAVEMENT_STONE`, `UK_CROSSWALK_STONE`, `ENHANCED_DRAIN`, `BIKE_LANE_LEFT/RIGHT/DOUBLE`
  exist at the top of `roads.py` (lines ~210-222) but were referenced nowhere and their `bne_*` / `m_enhanced_drain`
  materials were never declared. This was a real gap in the fork.

### 1.2 Surface wear / puddles (`server/roadwear.py` + native `wear_plan`)
- `roadwear.tile_chunks()` feeds road centre lines + `attrs` rows (half width, drive width, offset, lanes, oneway,
  class code, concrete flag, urban flag, OSM smoothness condition, per-road seed, paved flag, aisle flag, margin,
  leaves) to the compiled `earthfast.wear_plan` kernel.
- `roadwear.tier_of()` maps the settings' Road detail / `BNE_ROAD_WEAR` to tiers 0 (off), 1 (basic), 2 (full).
- Wear materials: tread, sealed, cracks, crack line, spot patch, pothole, manhole, oil, leaves (`roadwear.materials.json`).
- Puddles are a separate native `puddle_plan` + `bne_puddle` mesh part (Lua `wetlook.lua`).
- No `ROAD_DETAIL` 1-5 spec env; no country/preset-driven condition bias.

### 1.3 Markings (`server/markings.py`, `server/roadmarkings.py`, `server/roads.py`)
- `markings.Style` holds line colours/widths/dash patterns per country. Styles exist for US, CA, GB, IE, IM, JE, GG,
  DE, AT, CH, LI, LU, FR, MC, BE, NL, JP, AU, NZ, SE, NO, HK, PL. **IT and ES are missing** (fall through to `_WHITE`).
- `markings.lane_plan`, `stop_lines`, `wait_lines`, `give_way_lines`, `arrows`, `gores`, `m20` cover junction paint.
- No UK red-route paint, no kerb-side single/double yellow/red restriction lines, no UK road text (`STOP`, `A20`),
  no marking-density thinning. Crosswalks are drawn by `junctions.find` / `secrossings` / `designs` with stock
  `crossing_white`; the fork's `UK_CROSSWALK_STONE` material was never declared.

### 1.4 Pavements (`server/europewalks.py`, `server/sidewalks.py`, `server/roadside/roadmesh`)
- `europewalks.plan()` builds a per-side `Street(left, right, parking, village)` from `Walk(width, setback, height,
  surface)` when `BNE_EU_ROAD_DETAILS=on`. `PALETTES` provides weighted surface choices for ES/FR/GB/IE/IT/NL/PL/PT/RO;
  DE is missing (falls back to the generic palette in `street_surface`).
- `sidewalks.py` already supports `EU_SURFACES` (`bne_eu_walk_*`) and a `town_mat` marble/brick palette. The
  `europewalks` path can therefore already give left/right different surfaces in villages, and in `v2` town slabs
  read mapped `sidewalk:{left,right,both}:surface` tags, but the default town plan gives both sides the same surface and
  width.
- `europewalks.enabled()` only reads `BNE_EU_ROAD_DETAILS`; no `COUNTRY_CODE` override.
- Fork's UK kerb / block-paved pavement / crosswalk constants and bike lanes / enhanced drains were never wired.

### 1.5 Parking (`server/parking.py`, `server/streetparking.py`)
- `parking.curb_spots` places curbside parallel spots from hashed per-street eligibility; `parking.lot_spots`,
  `lot_markings`, `aisle_spots`, `aisle_markings` draw stalls (stock `line_white`); `streetparking.py` handles mapped
  roadside bays / private drives; `parking.finish_markings` orients and places them.
- Spot dimensions, clearances and stall material are module constants (US dimensions: 6.5 x 2.5 m spots, 9 m both
  sides, 2.6 x 5.5 m lot stalls), no country preset.

### 1.6 Cache keys / env machinery (`server/revisit.py`, `server/experimental.py`)
- `revisit.OUTPUT_ENV` names extra env vars that change output and are keyed whenever set; `_switch_keys()` hashes
  every `keyed_env(k)` entry in `os.environ`, so adding a name to `OUTPUT_ENV` keys it automatically (and
  `test_env_keys.test_output_settings_are_keyed` proves each value changes `switches_key`).
- `experimental.FEATURES`/`env_rules()` is only for the settings page's `BNE_*` switches; the new spec vars are not
  settings-page switches and are deliberately added to `OUTPUT_ENV` instead (no change to experimental tests).

### 1.7 Materials
- `eu_surfaces/main.materials.json`: `bne_eu_curb`, `bne_eu_asphalt_walk`, `bne_eu_frontage_asphalt`,
  `bne_eu_tactile`, `bne_eu_walk_{light_asphalt,concrete,slabs,pavers,pavers_mixed,stone,gravel}`.
- `buildings.materials.json` has `bne_sidewalk_brick`.
- `roadwear.materials.json` has all wear materials.
- **Missing** materials referenced by fork constants: `bne_uk_kerb`, `bne_uk_pavement_stone`, `bne_uk_crosswalk`,
  `bne_bikelane`. `test_prewarm.test_no_prefix_literal_is_a_material` fails until they are declared (or the constants
  are removed). A red road-paint material (`line_red` / `bne_line_red`) also does not exist; it will be declared with
  the existing stock paint alpha maps and a red base colour factor.

## 2. True gaps versus the v3 spec

| Milestone | Spec | Gap in existing tree |
|---|---|---|
| M1 | asphalt wear/roughness/potholes/patches, surface material variety, `ROAD_DETAIL` 1-5, LOD/RAM | `ROAD_DETAIL` absent; `tier_of` only BNE_ROAD_WEAR/setting; no country/preset condition bias; no LOD preset mapping |
| M2 | independent left/right pavement material/width, kerbs, access covers, UK pavement materials | fork UK pavement constants/materials missing; town plan gives identical both-side surface/width; DE palette missing; no access-cover plan on pavements |
| M3 | UK paint: single/double red/yellow, white, none, merge, ahead, STOP/A20, crossings, `ROAD_MARKING_DENSITY` | no red paint material/style, no kerb restriction lines, no UK text, no density thinning, crosswalk material not switchable |
| M4 | carparks, parking bays, presets | parking dimensions/markings are fixed US constants, no country preset |
| M5 | DE/FR/IT/ES/US expansion, `COUNTRY_CODE` | missing IT/ES marking styles, DE palette, no forced-country override, no presets module |

## 3. Milestone 1 implementation plan

1. Add `server/roadsystemv3.py`:
   - parse/canonicalise `COUNTRY_CODE` (GB/UK alias, DE, FR, IT, ES, US and any other ISO-2), `ROAD_DETAIL` (1-5),
     `ROAD_MARKING_DENSITY` (0.1-1.0 clamped); expose `active()`, `country_code()`, `detail_level()`,
     `detail_tier()`, `marking_density()`, deterministic `h01()` and `keep_marking()`.
   - `Preset` dataclass + `PRESETS` for GB/DE/FR/IT/ES/US + neutral default; wear/pavement/parking/paint/text/
     crosswalk rules.
2. Add the three env names to `revisit.OUTPUT_ENV` (tested by `test_env_keys.py`).
3. Wire `ROAD_DETAIL` into `roadwear.tier_of` (priority `BNE_ROAD_WEAR` > `ROAD_DETAIL` > setting/default) and add
   preset/detail condition bias in `roadwear.tile_chunks` via `roadsystemv3.wear_condition`.
4. Wire LOD default in `earthd.Connection.lod_px_now` from `roadsystemv3.lod_px()` (only when the mod has not sent an
   explicit `lodPx` and `ROAD_DETAIL` is set).
5. Declare fork/red/UK materials (M1 prerequisite for prewarm test).
6. Tests: new `server/tests/test_roadsystemv3.py`, then run existing roadwear/env/marking/sidewalk/parking suites.

M2-M5 are then wired one milestone at a time on the same thin spec layer, each followed by targeted tests; existing
behaviour with the three env vars unset remains byte-for-byte the default (no-op).

## 4. Implementation status (M1-M5 delivered)

All three spec env vars are in `revisit.OUTPUT_ENV`; with them unset every hook returns the stock output
(`test_roadsystemv3` proves `extras()` == `_extras_base()` and the env/preset defaults are neutral).

- **M1 (surface/detail)** — `roadwear.tier_of`: `BNE_ROAD_WEAR` > `ROAD_DETAIL` (1→0, 2→1, 3-5→2) > setting.
  `roadwear.tile_chunks(..., country=)`: condition bias by country preset and detail level via
  `roadsystemv3.wear_condition()` (unknown `-1` untouched, `0..1` clamped); `roads.build_tile` passes
  `line_country`. `earthd.Connection.lod_px_now`: protocol `lodPx` > `ROAD_DETAIL` (`DETAIL_LOD_PX`) > server
  `--lod-px`. RAM control: `ram_scale()` (1→0.6 … 5→1.4) scales the roads facts cache cap
  (`roads.FACTS_MEM_KEPT`) through `budget.facts_mem_kept()` in `budget.apply()` (unchanged when unset).
- **M2 (pavements)** — `roadsystemv3.tune_street()` called from `europewalks.plan()` while active: independent
  left/right hash-picked surface from the country palette and ±10 % width around the planned width; explicit
  mapped widths are not varied. Fork UK materials declared in `roadv3.materials.json`; GB/DE/FR/IT/ES/US presets.
- **M3 (markings)** — `roads.extras()` wrapped around `_extras_base()` (base untouched): GB paint variants
  (`uk_paint_plan`: red TfL routes in the London box use `bne_line_red`, kerb-side single/double yellow or red
  lines, centre suppression `none`), merge/ahead arrow strokes and STOP/A20 block-glyph road text placed as
  lane paint; `ROAD_MARKING_DENSITY` deterministically thins painted line/arrow/text strokes via
  `keep_marking()`. `build_tile` passes `lat=frame.lat0`; GB crosswalk material (`bne_uk_crosswalk`) is used
  for `crosswalk_look`.
- **M4 (parking)** — `parking._rules()` reads `roadsystemv3.parking_rules()` while active: curb spot length/
  width/curb offset/both-sides threshold/corner clearance, lot stall width/depth/aisle, lot stall-line geometry
  (`_row_segs`), aisle stalls/markings and stall line material. `build_tile` passes `country=line_country` to
  `curb_spots`.
- **M5 (expansion)** — IT (`_IT`) and ES (`_ES`) `markings.Style` entries added to `STYLES` (white centre lines,
  Italian 3/4.5 urban, Spanish 2/5.5 all broken lines); presets drive wear, pavements, marking style,
  crosswalk, parking and text for GB/DE/FR/IT/ES/US; `COUNTRY_CODE` overrides geography in
  `navgraph.country_at`, `europewalks.enabled/country_for/road_countries` (US forces European passes off;
  forced non-European codes are not exposed as European territories).

Tests: `server/tests/test_roadsystemv3.py` (28+ tests including lane count/width) plus existing `test_roads`, `test_roadwear`, `test_markings`,
`test_parking`, `test_european_sidewalks`, `test_sidewalks_v2`, `test_roadsurf*`, `test_surface`,
`test_europe_road_details`, `test_roadnet_eustreets`, `test_navgraph`, `test_prewarm` all pass. Pre-existing
unrelated failures left untouched: `test_env_keys.test_every_read_is_classified` (`BNGE_DEM_LEDGER_KEY`,
`BNGE_ROAD_ORDER`), and merge-fork mismatches in `test_experimental` / `test_plan_neutral` (fork/missing
experimental switches such as `BNE_BUMPS`, `BNE_DIRT_BUMP`).
