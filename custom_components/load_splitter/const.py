DOMAIN = "load_splitter"

CONF_POWER = "power_entity"
CONF_WASHER_RUNNING = "washer_running_entity"
CONF_WASHER_STATUS = "washer_status_entity"

OPT_HEATER_W = "heater_w"
OPT_IMMERSION_W = "immersion_w"
OPT_HEATER_MIN_W = "heater_min_w"
OPT_STEP_MIN_W = "step_min_w"
OPT_SHOWER_MIN_W = "shower_min_w"

DEFAULTS = {
    OPT_HEATER_W: 3200,
    OPT_IMMERSION_W: 2600,
    OPT_HEATER_MIN_W: 2950,
    OPT_STEP_MIN_W: 500,
    OPT_SHOWER_MIN_W: 6500,
}

SIGNAL_UPDATE = f"{DOMAIN}_update_{{}}"
EVENT_LOAD = f"{DOMAIN}_event"
