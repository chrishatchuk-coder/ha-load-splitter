from datetime import timedelta

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

DOMAIN = "load_splitter"


async def test_flow_setup_and_night_split(hass: HomeAssistant, freezer):
    await hass.config.async_set_time_zone("Europe/London")
    hass.states.async_set("sensor.untracked_power", "20", {"device_class": "power", "unit_of_measurement": "W"})
    hass.states.async_set("binary_sensor.washer_dryer_drying", "off")
    hass.states.async_set("sensor.washing_machine", "Idle")
    freezer.move_to("2026-12-03 00:30:00+00:00")

    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] == "form"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {
        "power_entity": "sensor.untracked_power",
        "washer_running_entity": "binary_sensor.washer_dryer_drying",
        "washer_status_entity": "sensor.washing_machine",
    })
    assert r["type"] == "create_entry"
    await hass.async_block_till_done()

    async def hold(w, secs):
        for _ in range(secs // 5):
            freezer.tick(timedelta(seconds=5))
            hass.states.async_set("sensor.untracked_power", str(w + (_ % 2)),
                                  {"device_class": "power", "unit_of_measurement": "W"})
            await hass.async_block_till_done()

    await hold(20, 600)
    await hold(3200, 3600)
    await hold(5800, 600)
    await hold(3200, 1200)
    await hold(20, 120)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()

    heater = float(hass.states.get("sensor.load_splitter_storage_heater_energy").state)
    imm = float(hass.states.get("sensor.load_splitter_immersion_energy").state)
    assert 4.6 < heater < 5.0, heater
    assert 0.35 < imm < 0.55, imm
    last = hass.states.get("sensor.load_splitter_last_load")
    assert last.state in ("Storage heater", "Immersion")
    assert last.attributes["recent"]

    # options flow round-trip
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {
        "heater_w": 3200, "immersion_w": 2600, "heater_min_w": 2900, "step_min_w": 800, "shower_min_w": 6500})
    assert r["type"] == "create_entry"
    await hass.async_block_till_done()
    # totals and the recent-loads list survive the reload
    assert float(hass.states.get("sensor.load_splitter_storage_heater_energy").state) >= heater - 0.01
    after = hass.states.get("sensor.load_splitter_last_load")
    assert after.attributes["recent"] == last.attributes["recent"]
    assert after.state == last.state
