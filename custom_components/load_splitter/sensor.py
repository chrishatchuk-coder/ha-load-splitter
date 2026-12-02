from __future__ import annotations

from homeassistant.components.sensor import (
    RestoreSensor, SensorDeviceClass, SensorEntity, SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .engine import KINDS, LABELS


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddEntitiesCallback) -> None:
    rt = entry.runtime_data
    ents: list[SensorEntity] = []
    for k in KINDS:
        ents.append(EnergySensor(rt, k))
    for k in (*KINDS, "unclassified"):
        ents.append(PowerSensor(rt, k))
    ents += [LastEventSensor(rt), ActiveSensor(rt)]
    async_add_entities(ents)


class Base(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, rt, key: str) -> None:
        self.rt = rt
        self._attr_unique_id = f"{rt.entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, rt.entry.entry_id)}, name="Load Splitter",
            manufacturer="Custom", model="Step-based load splitter",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, self.rt.signal, self._refresh))

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()


class EnergySensor(Base, RestoreSensor):
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2

    def __init__(self, rt, kind: str) -> None:
        super().__init__(rt, f"{kind}_energy")
        self.kind = kind
        self._attr_name = f"{LABELS[kind]} energy"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last and last.native_value is not None:
            try:
                self.rt.engine.totals[self.kind] += float(last.native_value)
            except (TypeError, ValueError):
                pass

    @property
    def native_value(self) -> float:
        return round(self.rt.engine.totals[self.kind], 3)


class PowerSensor(Base):
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, rt, kind: str) -> None:
        super().__init__(rt, f"{kind}_power")
        self.kind = kind
        self._attr_name = f"{LABELS.get(kind, 'Unclassified')} power"

    @property
    def native_value(self) -> int:
        return int(self.rt.engine.power_by_kind()[self.kind])


class LastEventSensor(Base):
    _attr_icon = "mdi:flash-alert"

    def __init__(self, rt) -> None:
        super().__init__(rt, "last_event")
        self._attr_name = "Last load"

    @property
    def native_value(self) -> str | None:
        ev = self._last()
        return LABELS.get(ev.kind, ev.kind) if ev else None

    def _last(self):
        evs = [e for e in self.rt.engine.events if e.kind != "ignore"]
        return evs[-1] if evs else None

    @property
    def extra_state_attributes(self) -> dict:
        ev = self._last()
        recent = [e.as_dict(self.rt.tz) for e in self.rt.engine.events if e.kind != "ignore"][-20:]
        return {
            "summary": ev.summary(self.rt.tz) if ev else None,
            "reason": ev.reason if ev else None,
            "recent": list(reversed(recent)),
        }


class ActiveSensor(Base):
    _attr_icon = "mdi:transmission-tower"
    _attr_native_unit_of_measurement = "loads"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, rt) -> None:
        super().__init__(rt, "active")
        self._attr_name = "Active loads"

    @property
    def native_value(self) -> int:
        return len(self.rt.engine.loads)

    @property
    def extra_state_attributes(self) -> dict:
        e = self.rt.engine
        return {
            "loads": e.active(),
            "level_w": int(e.level or 0),
            "background_w": int(e.base),
        }
