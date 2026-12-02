from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_POWER, CONF_WASHER_RUNNING, CONF_WASHER_STATUS, DEFAULTS, DOMAIN,
    OPT_HEATER_MIN_W, OPT_HEATER_W, OPT_IMMERSION_W, OPT_SHOWER_MIN_W, OPT_STEP_MIN_W,
)


def _watts(lo: int, hi: int, step: int = 50) -> selector.NumberSelector:
    return selector.NumberSelector(selector.NumberSelectorConfig(
        min=lo, max=hi, step=step, unit_of_measurement="W", mode=selector.NumberSelectorMode.BOX))


class LoadSplitterFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_POWER])
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title="Load Splitter", data=user_input)
        schema = vol.Schema({
            vol.Required(CONF_POWER, default="sensor.untracked_power"): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="power")),
            vol.Optional(CONF_WASHER_RUNNING, default="binary_sensor.washer_dryer_drying"):
                selector.EntitySelector(selector.EntitySelectorConfig(domain="binary_sensor")),
            vol.Optional(CONF_WASHER_STATUS, default="sensor.washing_machine"):
                selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
        })
        return self.async_show_form(step_id="user", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return LoadSplitterOptions()


class LoadSplitterOptions(OptionsFlow):
    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        cur = {**DEFAULTS, **self.config_entry.options}
        schema = vol.Schema({
            vol.Required(OPT_HEATER_W, default=cur[OPT_HEATER_W]): _watts(1000, 6000),
            vol.Required(OPT_IMMERSION_W, default=cur[OPT_IMMERSION_W]): _watts(1000, 6000),
            vol.Required(OPT_HEATER_MIN_W, default=cur[OPT_HEATER_MIN_W]): _watts(1000, 6000),
            vol.Required(OPT_STEP_MIN_W, default=cur[OPT_STEP_MIN_W]): _watts(300, 3000),
            vol.Required(OPT_SHOWER_MIN_W, default=cur[OPT_SHOWER_MIN_W]): _watts(3000, 15000, 100),
        })
        return self.async_show_form(step_id="init", data_schema=schema)
