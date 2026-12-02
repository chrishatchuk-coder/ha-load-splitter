"""Load Splitter: splits whole-house untracked power into individual loads."""
from __future__ import annotations

import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval

from .const import (
    CONF_POWER, CONF_WASHER_RUNNING, CONF_WASHER_STATUS, DEFAULTS, EVENT_LOAD,
    OPT_HEATER_MIN_W, OPT_HEATER_W, OPT_IMMERSION_W, OPT_SHOWER_MIN_W, OPT_STEP_MIN_W,
    SIGNAL_UPDATE,
)
from .engine import LABELS, Config, Context, Engine

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]


class Runtime:
    """Feeds the engine from HA state changes and tells the sensors to refresh."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        o = {**DEFAULTS, **entry.options}
        cfg = Config(
            heater_w=float(o[OPT_HEATER_W]), immersion_w=float(o[OPT_IMMERSION_W]),
            heater_min_w=float(o[OPT_HEATER_MIN_W]), step_min_w=float(o[OPT_STEP_MIN_W]),
            shower_min_w=float(o[OPT_SHOWER_MIN_W]),
        )
        self.tz = ZoneInfo(hass.config.time_zone)
        self.engine = Engine(cfg, self.tz)
        self.power_entity: str = entry.data[CONF_POWER]
        self.washer_running: str | None = entry.data.get(CONF_WASHER_RUNNING)
        self.washer_status: str | None = entry.data.get(CONF_WASHER_STATUS)
        self.last_w: float | None = None
        self.last_ts: float = 0.0
        self.signal = SIGNAL_UPDATE.format(entry.entry_id)

    def _ctx(self) -> Context:
        running = bool(self.washer_running) and self.hass.states.is_state(self.washer_running, "on")
        available = True
        if self.washer_status:
            st = self.hass.states.get(self.washer_status)
            available = st is not None and st.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        return Context(washer_running=running, washer_available=available)

    def _feed(self, ts: float, w: float) -> None:
        for ev in self.engine.update(ts, w, self._ctx()):
            if ev.kind == "ignore":
                continue
            data = ev.as_dict(self.tz)
            self.hass.bus.async_fire(EVENT_LOAD, data)
            if not self.hass.services.has_service("logbook", "log"):
                continue
            self.hass.async_create_task(self.hass.services.async_call(
                "logbook", "log",
                {"name": "Load splitter", "message": ev.summary(self.tz)},
                blocking=False,
            ))
        self.last_w, self.last_ts = w, ts

    @callback
    def on_power(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        if new is None:
            return
        try:
            w = float(new.state)
        except (TypeError, ValueError):
            return                              # unavailable/unknown: skip the sample
        self._feed(new.last_updated.timestamp(), w)

    @callback
    def on_tick(self, now) -> None:
        # The source only reports changes; repeat the last value so energy keeps counting.
        ts = now.timestamp()
        if self.last_w is not None and ts - self.last_ts >= 25:
            self._feed(ts, self.last_w)
        async_dispatcher_send(self.hass, self.signal)

    def label(self, kind: str) -> str:
        return LABELS.get(kind, kind)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    rt = Runtime(hass, entry)
    entry.runtime_data = rt
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(async_track_state_change_event(hass, [rt.power_entity], rt.on_power))
    entry.async_on_unload(async_track_time_interval(hass, rt.on_tick, timedelta(seconds=30)))
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
