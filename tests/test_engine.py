import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "load_splitter"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402
from engine import Context, Engine  # noqa: E402
from fixtures import DEC01, DEC01_START, DEC02, DEC02_START, TZ, samples  # noqa: E402


def run(start, buckets, ctx=None):
    eng = Engine(tz=TZ)
    events = []
    for ts, w in samples(start, buckets):
        events += eng.update(ts, w, ctx)
    return eng, events


def night_totals(eng):
    return eng.totals["storage_heater"], eng.totals["immersion"]


def test_dec01_bad_night_now_splits_correctly():
    # old automation booked heater 0.81 / immersion 7.75; true is about 7.7 / 1.5
    eng, _ = run(DEC01_START, DEC01)
    heater, imm = night_totals(eng)
    assert 7.2 <= heater <= 8.3, heater
    assert 1.0 <= imm <= 2.3, imm


def test_dec02_good_night_matches_automation():
    # fixed automation booked heater 7.95 / immersion 1.47
    eng, _ = run(DEC02_START, DEC02)
    heater, imm = night_totals(eng)
    assert 7.4 <= heater <= 8.4, heater
    assert 1.0 <= imm <= 2.2, imm


def test_dec02_morning_showers_found():
    eng, events = run(DEC02_START, DEC02)
    showers = [e for e in events if e.kind == "shower"]
    assert showers, [e.summary(TZ) for e in events]
    assert eng.totals["shower"] > 0.8


def test_glitch_before_load_does_not_poison_baseline():
    # the 1 Dec failure: a 600 W blip just before the heater starts
    t0 = datetime(2026, 12, 3, 0, 30, tzinfo=TZ).timestamp()
    eng = Engine(tz=TZ)
    t = t0
    for _ in range(120):                      # 10 min idle at ~15 W
        eng.update(t, 15); t += 5
    for _ in range(3):                        # 15 s blip
        eng.update(t, 620); t += 5
    for _ in range(12 * 120):                 # 2 h heater
        eng.update(t, 3215); t += 5
    for _ in range(60):
        eng.update(t, 15); t += 5
    assert eng.totals["storage_heater"] == pytest.approx(6.4, abs=0.15)
    assert eng.totals["immersion"] == pytest.approx(0.0, abs=0.01)


def test_stacked_immersion_and_drop_order():
    t = datetime(2026, 12, 3, 1, 0, tzinfo=TZ).timestamp()
    eng = Engine(tz=TZ)
    seq = [(15, 600), (3200, 1800), (5800, 600), (3200, 1800), (15, 300)]
    for w, secs in seq:
        for _ in range(secs // 5):
            eng.update(t, w); t += 5
    heater, imm = night_totals(eng)
    assert heater == pytest.approx(3.2 * (1800 + 600 + 1800) / 3600, rel=0.05)
    assert imm == pytest.approx(2.6 * 600 / 3600, rel=0.1)


def test_daytime_kettle_and_washer():
    t = datetime(2026, 12, 3, 10, 0, tzinfo=TZ).timestamp()
    eng = Engine(tz=TZ)
    for w, secs, ctx in [(100, 600, None), (3000, 180, None), (100, 600, None),
                         (2100, 900, Context(washer_running=True)), (100, 300, None)]:
        for _ in range(secs // 5):
            eng.update(t, w, ctx); t += 5
    kinds = [e.kind for e in eng.events]
    assert "kettle" in kinds and "washing" in kinds, kinds


def test_explanations_present():
    _, events = run(DEC01_START, DEC01)
    for e in events:
        if e.kind != "ignore":
            assert e.reason


def test_short_lone_night_burst_is_immersion():
    t = datetime(2026, 12, 3, 4, 0, tzinfo=TZ).timestamp()
    eng = Engine(tz=TZ)
    for w, secs in [(20, 600), (3400, 90), (20, 600)]:
        for _ in range(secs // 5):
            eng.update(t, w); t += 5
    assert eng.totals["storage_heater"] == 0
    assert eng.totals["immersion"] > 0.05


def test_towel_rail_pulses():
    # 2 Dec 19:28: ~1 kW for ~20 s every ~10 min, confirmed as the towel rail
    t = datetime(2026, 12, 2, 19, 20, tzinfo=TZ).timestamp()
    eng = Engine(tz=TZ)
    for _ in range(3):
        for w, secs in [(60, 580), (1000, 20)]:
            for _ in range(secs // 5):
                eng.update(t, w); t += 5
    for _ in range(120):
        eng.update(t, 60); t += 5
    assert [e.kind for e in eng.events] == ["towel_rail"] * 3
    assert eng.totals["towel_rail"] == pytest.approx(3 * 0.94 * 20 / 3600, rel=0.35)
    assert sum(v for k, v in eng.totals.items() if k != "towel_rail") == 0


def test_towel_rail_on_top_of_heater():
    t = datetime(2026, 12, 3, 1, 0, tzinfo=TZ).timestamp()
    eng = Engine(tz=TZ)
    for w, secs in [(20, 600), (3200, 1200), (4000, 20), (3200, 1200), (20, 300)]:
        for _ in range(secs // 5):
            eng.update(t, w); t += 5
    assert "towel_rail" in [e.kind for e in eng.events]
    assert eng.totals["immersion"] == 0


def test_towel_rail_warming_up():
    # 2 Dec 21:08: just switched back on, 0.61 kW for 123 s
    t = datetime(2026, 12, 2, 21, 0, tzinfo=TZ).timestamp()
    eng = Engine(tz=TZ)
    for w, secs in [(60, 300), (670, 125), (60, 300)]:
        for _ in range(secs // 5):
            eng.update(t, w); t += 5
    assert [e.kind for e in eng.events] == ["towel_rail"]


def _feed(eng, seq):
    for ts, w in seq:
        eng.update(ts, w)


def test_sparse_samples_across_a_drop_3dec():
    # 3 Dec 00:59:14.8 -> 00:59:15.6: 5745 -> 3192 W with readings under a second apart.
    # The old median averaged them and split the drop in two; the immersion was never closed.
    t0 = datetime(2026, 12, 3, 0, 30, tzinfo=TZ).timestamp()
    eng = Engine(tz=TZ)
    t = t0
    seq = []
    for _ in range(120):
        seq.append((t, 60)); t += 5
    for _ in range(12 * 13):                  # heater + immersion together
        seq.append((t, 5745)); t += 5
    seq += [(t - 0.2, 5745), (t + 0.6, 3192), (t + 4.8, 3193), (t + 14.9, 3183)]
    t += 15
    for _ in range(12 * 120):                 # heater alone for 2 h
        seq.append((t, 3190)); t += 5
    for _ in range(60):
        seq.append((t, 60)); t += 5
    _feed(eng, seq)
    heater, imm = eng.totals["storage_heater"], eng.totals["immersion"]
    assert heater == pytest.approx(3.13 * (13 + 120) / 60, rel=0.06), heater
    assert imm == pytest.approx(2.55 * 13 / 60, rel=0.25), imm


def test_missed_switch_off_is_reconciled():
    t = datetime(2026, 12, 3, 1, 0, tzinfo=TZ).timestamp()
    eng = Engine(tz=TZ)
    # immersion drops away in a 2.5 s ramp of three readings (each step under the threshold)
    seq = [(20, 600), (3200, 1200), (5800, 600)]
    for w, secs in seq:
        for _ in range(secs // 5):
            eng.update(t, w); t += 5
    for w in (5400, 5000, 4600, 4200, 3800, 3400):
        eng.update(t, w); t += 15
    for _ in range(12 * 60):
        eng.update(t, 3200); t += 5
    for _ in range(60):
        eng.update(t, 20); t += 5
    assert eng.totals["storage_heater"] == pytest.approx(3.2 * 5490 / 3600, rel=0.03), eng.totals
    assert eng.totals["immersion"] < 0.6, eng.totals
