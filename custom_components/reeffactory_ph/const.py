"""Constants for the Reef Factory pH Meter integration."""

DOMAIN = "reeffactory_ph"
PLATFORMS = ["sensor", "binary_sensor", "number", "switch", "button"]

WS_PATH = "controler"
WS_SUBPROTOCOL = "arduino"

PING_INTERVAL = 30  # seconds
PONG_TIMEOUT = 10  # seconds
CALIBRATION_UNLOCK_TIMEOUT = 300  # seconds (auto-relock)

PH_SCALE_FACTOR = 10000

CONF_PH_UPDATE_INTERVAL = "ph_update_interval"
CONF_PH_FILTER_MODE = "ph_filter_mode"
CONF_PH_LIVE_DURING_CALIBRATION = "ph_live_during_calibration"

PH_FILTER_MODE_AVERAGE = "average"
PH_FILTER_MODE_LATEST = "latest"
PH_FILTER_MODES = [PH_FILTER_MODE_AVERAGE, PH_FILTER_MODE_LATEST]

DEFAULT_PH_UPDATE_INTERVAL = 60  # seconds (0 = live / unfiltered)
DEFAULT_PH_FILTER_MODE = PH_FILTER_MODE_AVERAGE
DEFAULT_PH_LIVE_DURING_CALIBRATION = True

SIGNAL_DATA_UPDATED = f"{DOMAIN}_data_updated"
SIGNAL_CONNECTION_STATE = f"{DOMAIN}_connection_state"
SIGNAL_CALIBRATION_LOCK = f"{DOMAIN}_calibration_lock"