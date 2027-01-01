"""
TARA Default Parameters for Uganda
Source: UNRA HDM-4 Calibration 2024, Highway-1 Excel Model, MoFPED guidelines
"""

# Economic parameters
# EOCK, FEP and NTP: Uganda's national parameters, commissioned by the Ministry of Finance: Queen's University
# Development Discussion Paper 403, https://ideas.repec.org/p/qed/dpaper/403.html. Until January 2027: 12 % and 7.5 %
EOCK = 0.11  # Economic Opportunity Cost of Capital (discount rate)
FEP = 0.0725  # Foreign Exchange Premium
NTP = 0.01   # Non-Tradable Premium
SCF = 1 / (1 + FEP)  # Standard Conversion Factor = 0.932

# Analysis parameters
ANALYSIS_PERIOD = 20  # years from first year of operation
BASE_YEAR = 2026
RESIDUAL_VALUE_FACTOR = 0.75  # % of EPC as residual value at end of analysis

# Vehicle classes
VEHICLE_CLASSES = ["Cars", "Buses_LGV", "HGV", "Semi_Trailers"]

# Share of each class when no count is given
DEFAULT_VEHICLE_SPLIT = {"Cars": 0.45, "Buses_LGV": 0.25, "HGV": 0.20, "Semi_Trailers": 0.10}

VEHICLE_CLASS_LABELS = {
    "Cars": "Cars / Light Vehicles",
    "Buses_LGV": "Buses & Light Goods Vehicles",
    "HGV": "Heavy Goods Vehicles",
    "Semi_Trailers": "Semi-Trailers / Articulated",
}

# Vehicle Operating Costs (USD/vehicle-km) — from Highway-1 model
# These are representative values; actual values depend on IRI/roughness
VOC_RATES = {
    "without_project": {
        "Cars": 0.180,
        "Buses_LGV": 0.490,
        "HGV": 0.930,
        "Semi_Trailers": 1.600,
    },
    "with_project": {
        "Cars": 0.126,
        "Buses_LGV": 0.343,
        "HGV": 0.650,
        "Semi_Trailers": 1.120,
    },
}

# Value of Time (USD/vehicle-km) — from Highway-1 model
VOT_RATES = {
    "without_project": {
        "Cars": 0.040,
        "Buses_LGV": 0.110,
        "HGV": 0.210,
        "Semi_Trailers": 0.353,
    },
    "with_project": {
        "Cars": 0.028,
        "Buses_LGV": 0.078,
        "HGV": 0.148,
        "Semi_Trailers": 0.247,
    },
}

# Accident Costs (USD/vehicle-km) — from Highway-1 model
ACCIDENT_RATES = {
    "without_project": {
        "Cars": 0.013,
        "Buses_LGV": 0.035,
        "HGV": 0.070,
        "Semi_Trailers": 0.114,
    },
    "with_project": {
        "Cars": 0.009,
        "Buses_LGV": 0.025,
        "HGV": 0.050,
        "Semi_Trailers": 0.080,
    },
}

# Traffic growth has no standard value: a person gives it for each appraisal. This is shown beside the question.
RECENT_ECONOMIC_GROWTH = "Uganda's economy grew 6.1% in 2023/24 and 6.3% in 2024/25"
RECENT_ECONOMIC_GROWTH_SOURCE = "World Bank, Uganda Economic Update, December 2025"
RECENT_ECONOMIC_GROWTH_URL = (
    "https://www.worldbank.org/en/country/uganda/publication/"
    "uganda-economic-update-cultivating-prosperity-through-agro-industrialization-26th-edition"
)

# Generated traffic
PRICE_ELASTICITY_DEMAND = -0.5  # From Highway-1 model

# Maintenance costs (USD/km) — representative values
MAINTENANCE_COSTS = {
    "without_project": {
        "routine_annual": 2560,       # USD/km/year
        # No big repair is assumed: a person gives one, with its year, on each appraisal
    },
    "with_project": {
        "routine_annual": 4500,       # USD/km/year
        "periodic": 91100,            # USD/km
        "periodic_frequency_years": 10,
        "major": 214795,              # USD/km (end of life)
    },
}

# What the road can be after the works: a person says which on each appraisal. A gravel road has no standard values.
FINISHED_SURFACES = ("sealed", "gravel")

# Construction cost benchmarks (USD/km) — for validation
CONSTRUCTION_COST_BENCHMARKS = {
    "gravel_to_paved_rural": {"low": 250000, "typical": 400000, "high": 600000},
    "gravel_to_paved_urban": {"low": 500000, "typical": 800000, "high": 1500000},
    "rehabilitation_paved": {"low": 100000, "typical": 200000, "high": 400000},
    "new_dual_carriageway": {"low": 1000000, "typical": 2000000, "high": 4000000},
}

# Construction phasing defaults
DEFAULT_CONSTRUCTION_YEARS = 3
DEFAULT_CONSTRUCTION_PHASING = {1: 0.40, 2: 0.30, 3: 0.30}

# Economic conversion factors
ECONOMIC_CONVERSION = {
    "imported_materials_share": 0.40,
    "local_materials_share": 0.20,
    "skilled_labour_share": 0.15,
    "unskilled_labour_share": 0.15,
    "tax_share": 0.10,
    "shadow_wage_unskilled": 0.70,  # Factor applied to market wage
    "skilled_labour_factor": 1.00,
}

# Road capacity defaults (vehicles/day)
ROAD_TYPE_LABELS = {"two_lane_paved": "Two lanes", "dual_carriageway": "Dual carriageway"}  # as the Costs step asks
ROAD_CAPACITY = {
    "single_lane_gravel": 1000,
    "two_lane_gravel": 3000,
    "two_lane_paved": 8000,
    "dual_carriageway": 25000,
}

# IRI benchmarks by surface type (m/km)
IRI_BENCHMARKS = {
    "paved_good": {"min": 2, "max": 4},
    "paved_fair": {"min": 4, "max": 6},
    "paved_poor": {"min": 6, "max": 10},
    "gravel_good": {"min": 6, "max": 10},
    "gravel_fair": {"min": 10, "max": 14},
    "gravel_poor": {"min": 14, "max": 20},
    "earth": {"min": 12, "max": 25},
}

# Sensitivity analysis defaults
SENSITIVITY_VARIABLES = {
    "construction_cost": {"test_range": [-0.20, -0.10, 0.10, 0.20, 0.30]},
    "traffic_volume": {"test_range": [-0.30, -0.20, -0.10, 0.10, 0.20]},
    "traffic_growth": {"test_range": [-0.02, -0.01, 0.01, 0.02]},  # Absolute change
    "voc_savings": {"test_range": [-0.30, -0.20, -0.10, 0.10]},
    "discount_rate": {"test_values": [0.06, 0.08, 0.10, 0.11, 0.12, 0.15, 0.18]},
    "construction_delay": {"test_values": [1, 2, 3]},  # Additional years
}

# WorldPop parameters
WORLDPOP_API_URL = "https://api.worldpop.org/v1/services/stats"
WORLDPOP_DATASET = "wpgppop"
WORLDPOP_YEAR = 2020
WORLDPOP_RASTER_URL = "https://data.worldpop.org/GIS/Population/Global_2000_2020/{year}/UGA/uga_ppp_{year}.tif"
WORLDPOP_RASTER_DIR = "data/worldpop"
POPULATION_BUFFERS_KM = [2.0, 5.0, 10.0]
UGANDA_POPULATION_GROWTH_RATE = 0.03  # ~3% per year for extrapolating 2020→current

# Density classification thresholds (people/km²)
DENSITY_THRESHOLDS = {
    "rural": 150,       # < 150/km²
    "peri-urban": 1500,  # 150–1500/km²
    "urban": float("inf"),  # > 1500/km²
}

# Uganda poverty estimates (UBOS 2019/20 survey)
POVERTY_HEADCOUNT_RATIO = {
    "rural": 0.24,
    "peri-urban": 0.16,
    "urban": 0.12,
    "national": 0.21,
}

# Equity parameters
# Hospitals, clinics, schools and markets this near the road are counted. 2 km is the walking distance of the UN Rural
# Access Index, https://unstats.un.org/bigdata/task-teams/rural-access/index.cshtml; using it for facilities is TARA's choice
FACILITY_DISTANCE_KM = 2.0
POVERTY_LINE_USD_DAY = 2.15  # World Bank international poverty line
WALKING_SPEED_KMH = 4.5
CYCLING_SPEED_KMH = 15


# Claude models
# The per-frame assessor in video/vision_assess.py is the hackathon pipeline and is
# replaced by the condition/ package. Narratives use the current Sonnet.
# The video assessor and the chat agent use Anthropic's most capable generally available model:
# https://platform.claude.com/docs/en/about-claude/models/overview
# Retirement dates: https://platform.claude.com/docs/en/about-claude/model-deprecations
LEGACY_VISION_MODEL = "claude-fable-5-2"
AGENT_MODEL = "claude-fable-5-2"
# Output limits include the model's thinking, which cannot be switched off.
VISION_MAX_TOKENS = 16_000
AGENT_MAX_TOKENS = 16_000
NARRATIVE_MODEL = "claude-sonnet-5-5"
NARRATIVE_UNAVAILABLE = "Narrative unavailable"


# Video analysis (video/): where a frame may be placed on the GPS track. Judgement, not from a standard.
VIDEO_GPS_TOLERANCE_S = 5.0       # a frame this close in time to a track point may take that point's position
VIDEO_GPS_MAX_GAP_S = 60.0        # positions are not interpolated across a longer hole in the track
VIDEO_MAX_RATED_GAP_S = 60.0      # two sections further apart than this in time do not meet: the road between was not filmed

# Clock sync (condition/clock.py): camera clock measured against GPS speed
CLOCK_HZ = 10.0                  # yaw and GPS heading rate are compared on a grid of this many samples a second
CLOCK_SEARCH_S = 120.0           # offsets searched: plus or minus this many seconds
CLOCK_CLIPS_AT_ONCE = 4  # clips read at the same time; changes the time taken, never the result
CLOCK_STEP_S = 0.1               # offset search step
CLOCK_SMOOTH_S = 2.0             # both signals are averaged over this long before they are compared
CLOCK_MIN_OVERLAP_S = 60.0       # video that must overlap GPS heading rate before any answer is given
CLOCK_MIN_CORRELATION = 0.3      # correlation needed before the bend match counts as clear
CLOCK_MIN_MARGIN = 0.15          # the best match must beat every match more than CLOCK_PEAK_GUARD_S away by this
CLOCK_TOLERANCE_S = 1.5          # a clear bend match this close to zero confirms the camera clock
CLOCK_PEAK_GUARD_S = 5.0         # matches this close to the best one are the same peak
CLOCK_MAX_GPS_GAP_S = 3.0        # GPS positions are not interpolated across a longer dropout
CLOCK_MIN_GPS_SPEED_MPS = 2.0    # below this speed GPS heading means nothing and is left out
CLOCK_FLOW_PAIRS_PER_S = 10.0    # pairs of consecutive frames compared per second of video
CLOCK_MOTION_WIDTH_PX = 320      # width of the small grey copy used to measure motion only
CLOCK_YAW_ROWS = (0.30, 0.60)    # band of the picture, as fractions of its height, whose sideways motion is read

# --- Referencing (condition engine, stage 3) ---
ROAD_LIMIT_MAX_DISTANCE_M = 50.0  # a road start or end point further than this from the primary track is an error
PASS_MAX_LATERAL_M = 15.0         # a pass whose track sits further than this from the reference line is flagged off_line
PASS_SEARCH_M = 100.0             # trackpoints further than this from the reference line are not on this road at all
PASS_MAX_GPS_GAP_S = 3.0          # coverage is not counted across a longer GPS gap
PASS_MIN_COVERAGE = 0.5           # a pass covers a section when its track spans at least this share of it


# ---------------------------------------------------------------------------
# Basemap tiles
# ---------------------------------------------------------------------------
# Default: the OpenStreetMap standard tile layer. Its usage policy
# (https://operations.osmfoundation.org/policies/tiles/) asks for visible
# attribution, the exact HTTPS URL below, and the browser's Referer header
# (sent by default); it suits a low-traffic app, not heavy or bulk use.
# CARTO raster basemaps need an API key since September 2026
# (https://docs.carto.com/faqs/carto-basemaps). Set TARA_CARTO_KEY in the
# environment to use CARTO Voyager instead. The key is never written to a file.
OSM_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
OSM_TILE_ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
CARTO_TILE_URL = "https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png?key="
CARTO_TILE_ATTR = (
    '&copy; <a href="https://carto.com/attributions">CARTO</a> '
    '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
)
TILE_MAX_ZOOM = 19


def basemap_tiles() -> tuple[str, str, str]:
    """Return ``(url, attribution, source)`` for the map tile layer.

    Uses CARTO Voyager when ``TARA_CARTO_KEY`` is set, otherwise the
    OpenStreetMap standard tiles. ``source`` is ``"carto"`` or ``"osm"``.
    """
    import os

    key = os.environ.get("TARA_CARTO_KEY", "").strip()
    if key:
        return CARTO_TILE_URL + key, CARTO_TILE_ATTR, "carto"
    return OSM_TILE_URL, OSM_TILE_ATTR, "osm"


# --- Frame quality (condition engine, stage 4) ---
# Set after looking at 420 real frames (11 Dec 2026): none was blurred or badly exposed, so these
# catch only extremes. They are not tuned to separate good frames from bad ones.
FRAME_BLUR_SHARE_OF_MEDIAN = 0.2  # a frame under this share of its pass's median sharpness is flagged blurred
FRAME_DARK_BRIGHTNESS = 30.0      # mean grey (0 to 255) of the rating view below this is flagged dark
FRAME_WASHED_OUT_SHARE = 0.5      # more than this share of the rating view at 240 or above is flagged washed_out
SECTION_MIN_USABLE_SHARE = 0.6    # a pass's section with fewer usable frames than this share of its targets is thin


# --- The rater (condition engine, stage 6) ---
# Models that take a 1920 x 1080 frame without resizing it (the high-resolution tier, Claude 4.7 and
# later: long edge up to 2,576 px). Standard US dollar prices per million tokens, read on 11 Dec 2026 from
# https://platform.claude.com/docs/en/about-claude/pricing ; prices are settings, check them before a run.
RATING_MODELS = {
    "claude-fable-5-2": {"input": 8.0, "output": 40.0},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0},
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0},
}
# The Message Batches API costs half the standard price:
# https://platform.claude.com/docs/en/build-with-claude/batch-processing
RATING_BATCH_PRICE_FACTOR = 0.5
# Image limits and token rule: https://platform.claude.com/docs/en/build-with-claude/vision
RATING_IMAGE_PATCH_PX = 28          # one visual token per 28 x 28 px patch
RATING_IMAGE_MAX_LONG_EDGE_PX = 2576  # above this the API resizes (we ask it to refuse instead)
RATING_IMAGE_MAX_TOKENS = 4784      # above this the API resizes
RATING_MAX_IMAGES = 20              # above 20 images in one request a stricter size rule applies
# "A Message Batch is limited to either 100,000 Message requests or 256 MB in size, whichever is
# reached first": https://platform.claude.com/docs/en/build-with-claude/batch-processing
RATING_MAX_BATCH_REQUESTS = 100_000
RATING_MAX_BATCH_BYTES = 256_000_000  # read as decimal megabytes, the lower reading
# A run larger than this is split, in job order, into several batches (stage 14). A judgement, not a
# published number: it leaves room below the 256 MB limit for the JSON around the requests and for
# doubt over decimal or binary megabytes.
RATING_BATCH_BUDGET_BYTES = 200_000_000
# Own settings, not tuned; they change only on calibration data (standing rule 4).
RATING_MAX_TOKENS = 6000            # output allowance per request, thinking included
RATING_EFFORT = "high"              # output_config.effort
# The schema check (stage 16): one direct, text-only request that only has to show the API compiles
# the answer schema. Any answer at all proves that, so the output is kept as small as possible.
RATING_SCHEMA_CHECK_MAX_TOKENS = 16
# Used only for the cost ceiling, which must err high. Text is counted at 3 characters a token
# (English prose runs nearer 4), and a fixed allowance covers the JSON schema, the frame labels and
# the request wrapper (the schema alone is about 1,000 tokens).
RATING_TEXT_CHARS_PER_TOKEN = 3.0
RATING_REQUEST_OVERHEAD_TOKENS = 2000

# --- Condition engine: exports (stage 10) ---
EXPORT_SEGMENT_LENGTHS_M = (500, 1000)  # default lengths of `condition export`; whole multiples of the section length
HOMOGENEOUS_MIN_LENGTH_M = 200.0        # a shorter run joins its nearest neighbour in class; a judgement, not a standard
