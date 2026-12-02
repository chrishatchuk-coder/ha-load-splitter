# Load Splitter

Splits whole-house *untracked* power (house load minus plug-metered loads and EV charging)
into individual loads: storage heater, immersion, shower, kettle, cooking, coffee machine,
washer-dryer.

It works on **steps**: a load switching on shows as a jump, switching off as a drop. Each
running load is tracked separately, the measured power is shared between running loads in
proportion to their step size, and each load is classified.

## Rules

| Load | Rule |
|---|---|
| Storage heater | Night (23:00–05:30) step ≥ 2.95 kW with no heater running, confirmed after 10 min; or the heater half of a ≥ 5 kW step that starts both together. A drop that could be either the heater or a same-size top-up keeps the heater running. |
| Immersion | Night step on top of the heater; lone night step < 2.95 kW; lone heater-sized burst under 10 min; 2.3–2.95 kW in off-peak hours (00:30–07:30) — the immersion is on the off-peak supply. |
| Shower | Step ≥ 6.5 kW (outside night hours) |
| Coffee machine | 1.0–2.2 kW for ≤ 2 min |
| Washer-dryer | ≤ 2.6 kW while the washer-dryer runs; or 1.5–2.6 kW for 8–40 min outside mealtimes when the washer is offline |
| Kettle | 2.2–3.8 kW for ≤ 6 min, not within 15 min of cooking |
| Towel rail | 0.5–1.15 kW for 15 s – 10 min (thermostat top-ups; longer while warming up) |
| Cooking | Anything else ≥ 0.5 kW (night: small unexplained loads are ignored) |
| Off-peak 2–4.5 kW load starting 05:30–07:30 that runs 40+ min | Night load (heater/immersion by size) |

Thresholds are on the integration's **Configure** screen.

## Entities (device "Load Splitter")

- `sensor.load_splitter_<kind>_energy` — kWh, total increasing (Energy dashboard ready)
- `sensor.load_splitter_<kind>_power` — W allocated right now, plus `unclassified_power`
  for daytime loads still running (classified when they end)
- `sensor.load_splitter_last_load` — last finished load; attributes `summary`, `reason`,
  and `recent` (last 20 with start, minutes, step, kWh, reason)
- `sensor.load_splitter_active_loads` — count; attributes list each running load,
  the smoothed level and the background it is measured from

Every finished load is also written to the logbook with its reason, and fired as a
`load_splitter_event` event for automations.

## Install

HACS → ⋮ → Custom repositories → this repo, type *Integration* → install → restart →
Settings → Devices & services → Add integration → Load Splitter.

## Timeline card (apexcharts-card)

```yaml
type: custom:apexcharts-card
header: { show: true, title: Loads — last 24 h }
graph_span: 24h
stacked: true
apex_config:
  chart: { height: 320 }
  legend: { show: true }
series:
  - { entity: sensor.load_splitter_storage_heater_power, name: Heater, type: area, color: '#e4572e', group_by: { func: avg, duration: 2min } }
  - { entity: sensor.load_splitter_immersion_power, name: Immersion, type: area, color: '#f3a712', group_by: { func: avg, duration: 2min } }
  - { entity: sensor.load_splitter_shower_power, name: Shower, type: area, color: '#29335c', group_by: { func: avg, duration: 2min } }
  - { entity: sensor.load_splitter_cooking_power, name: Cooking, type: area, color: '#a8c686', group_by: { func: avg, duration: 2min } }
  - { entity: sensor.load_splitter_kettle_power, name: Kettle, type: area, color: '#669bbc', group_by: { func: avg, duration: 2min } }
  - { entity: sensor.load_splitter_washer_dryer_power, name: Washer, type: area, color: '#8e7dbe', group_by: { func: avg, duration: 2min } }
  - { entity: sensor.load_splitter_coffee_machine_power, name: Coffee, type: area, color: '#6b4226', group_by: { func: avg, duration: 2min } }
  - { entity: sensor.load_splitter_towel_rail_power, name: Towel rail, type: area, color: '#e07a5f', group_by: { func: avg, duration: 2min } }
  - { entity: sensor.load_splitter_unclassified_power, name: Pending, type: area, color: '#999999', group_by: { func: avg, duration: 2min } }
  - { entity: sensor.untracked_power, name: Measured, type: line, stack_group: raw, color: '#ffffff', stroke_width: 1, group_by: { func: avg, duration: 2min } }
```

The shaded bands should fill the white line. Where the line sits above the bands for a
long stretch, something was missed; the logbook says why each band was chosen.

## Tests

`pytest tests` replays two real nights (1 and 2 Dec 2026) plus synthetic cases.
`pytest tests_ha` runs the integration inside a real Home Assistant test instance.
