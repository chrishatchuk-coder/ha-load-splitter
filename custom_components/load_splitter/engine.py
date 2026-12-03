"""Step-based load splitter. Pure Python, no Home Assistant imports.

Feed it whole-house "untracked" power samples. It watches for step changes
(a load switching on or off), tracks each running load separately, shares the
measured power between running loads in proportion to their step size, and
classifies each load (storage heater, immersion, shower, kettle, ...).

Night loads are classified the moment they start so their energy is booked
live (hourly charts stay right). Daytime loads are classified when they end,
because duration is part of the rule.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from itertools import combinations
from statistics import median, median_low

KINDS = (
    "storage_heater",
    "immersion",
    "shower",
    "kettle",
    "cooking",
    "coffee",
    "washing",
    "towel_rail",
)

LABELS = {
    "storage_heater": "Storage heater",
    "immersion": "Immersion",
    "shower": "Shower",
    "kettle": "Kettle",
    "cooking": "Cooking",
    "coffee": "Coffee machine",
    "washing": "Washer-dryer",
    "towel_rail": "Towel rail",
    "ignore": "Ignored",
}


@dataclass
class Config:
    heater_w: float = 3200.0          # storage heater nominal
    immersion_w: float = 2600.0       # immersion nominal
    heater_min_w: float = 2950.0      # lone night step at/above this = heater
    step_min_w: float = 500.0         # smaller changes are not loads
    shower_min_w: float = 6500.0
    night_start: int = 23 * 60        # minutes past midnight, local
    night_end: int = 5 * 60 + 30
    offpeak_start: int = 30
    offpeak_end: int = 7 * 60 + 30
    median_window_s: float = 12.0     # removes single-sample glitches
    base_cap_w: float = 300.0         # background can never exceed this
    max_load_h: float = 8.0
    min_load_s: float = 30.0          # shorter = meter glitch (SolaX spikes last ~20 s)


@dataclass
class Load:
    lid: int
    start: float
    nominal: float
    step_w: float
    kind: str | None = None           # None = classify at end
    reason: str = ""
    kwh: float = 0.0                  # energy allocated so far
    rate_w: float = 0.0               # last allocated power
    washer_seen: bool = False         # washer-dryer ran at some point during this load
    heater_candidate: bool = False    # lone heater-sized night step, confirmed after 10 min


@dataclass
class Event:
    kind: str
    start: float
    end: float
    step_w: float
    kwh: float
    reason: str

    @property
    def minutes(self) -> float:
        return (self.end - self.start) / 60

    def as_dict(self, tz: tzinfo) -> dict:
        s = datetime.fromtimestamp(self.start, tz)
        return {
            "kind": self.kind,
            "label": LABELS.get(self.kind, self.kind),
            "start": s.isoformat(timespec="seconds"),
            "end": datetime.fromtimestamp(self.end, tz).isoformat(timespec="seconds"),
            "minutes": round(self.minutes, 1),
            "step_w": int(self.step_w),
            "kwh": round(self.kwh, 3),
            "reason": self.reason,
        }

    def summary(self, tz: tzinfo) -> str:
        s = datetime.fromtimestamp(self.start, tz).strftime("%H:%M")
        return (f"{LABELS.get(self.kind, self.kind)}: {s}, {self.minutes:.1f} min, "
                f"+{int(self.step_w)} W step, {self.kwh:.3f} kWh — {self.reason}")


@dataclass
class Context:
    washer_running: bool = False
    washer_available: bool = True


class Engine:
    def __init__(self, config: Config | None = None, tz: tzinfo = timezone.utc,
                 totals: dict[str, float] | None = None) -> None:
        self.cfg = config or Config()
        self.tz = tz
        self.totals: dict[str, float] = {k: 0.0 for k in KINDS}
        if totals:
            self.totals.update({k: float(v) for k, v in totals.items() if k in KINDS})
        self.loads: list[Load] = []
        self.events: deque[Event] = deque(maxlen=50)
        self._win: deque[tuple[float, float]] = deque()
        self._idle: deque[tuple[float, float]] = deque()
        self._next_id = 1
        self.level: float | None = None
        self.settled: float | None = None
        self._offset_since: float | None = None
        self.base = 0.0
        self._last_ts: float | None = None
        self._last_cooking = -1e12
        self._mismatch_since: float | None = None

    # ---------- helpers ----------
    def _mins(self, ts: float) -> int:
        d = datetime.fromtimestamp(ts, self.tz)
        return d.hour * 60 + d.minute

    def _in(self, m: int, a: int, b: int) -> bool:
        return a <= m < b if a <= b else (m >= a or m < b)

    def is_night(self, ts: float) -> bool:
        return self._in(self._mins(ts), self.cfg.night_start, self.cfg.night_end)

    def is_offpeak(self, ts: float) -> bool:
        return self._in(self._mins(ts), self.cfg.offpeak_start, self.cfg.offpeak_end)

    def _heater_running(self) -> bool:
        return any(ld.kind == "storage_heater" for ld in self.loads)

    def _new_load(self, ts: float, nominal: float, step: float,
                  kind: str | None, reason: str) -> Load:
        ld = Load(self._next_id, ts, max(nominal, 1.0), step, kind, reason)
        self._next_id += 1
        self.loads.append(ld)
        return ld

    # ---------- main entry ----------
    def update(self, ts: float, power_w: float, ctx: Context | None = None) -> list[Event]:
        """Feed one sample. Returns events finished by this sample."""
        ctx = ctx or Context()
        finished: list[Event] = []
        p = max(float(power_w), 0.0)

        # 1. energy for the interval since the previous sample, at the old level
        if self._last_ts is not None and self.level is not None:
            dt = ts - self._last_ts
            if 0 < dt <= 600:
                self._allocate(dt)
        self._last_ts = ts

        # 2. smoothed level
        self._win.append((ts, p))
        while self._win and ts - self._win[0][0] > self.cfg.median_window_s:
            self._win.popleft()
        # median_low: with an even count, take a real reading rather than averaging
        # the two either side of a step (which halves the step)
        self.level = median_low(v for _, v in self._win)
        if self.settled is None:
            self.settled = self.level

        # 3. background while idle
        if not self.loads:
            self._idle.append((ts, self.level))
            while self._idle and ts - self._idle[0][0] > 300:
                self._idle.popleft()
            self.base = min(median(v for _, v in self._idle), self.cfg.base_cap_w)

        # 4. step detection
        diff = self.level - self.settled
        if abs(diff) >= self.cfg.step_min_w:
            if diff > 0:
                self._step_up(ts, diff, ctx)
            else:
                finished += self._step_down(ts, -diff, ctx)
            self.settled = self.level
            self._offset_since = None
        elif abs(diff) < self.cfg.step_min_w / 3:
            self.settled = self.level          # slow drift
            self._offset_since = None
        else:                                  # part-step: absorb if it persists 60 s
            if self._offset_since is None:
                self._offset_since = ts
            elif ts - self._offset_since > 60:
                self.settled = self.level
                self._offset_since = None

        if ctx.washer_running:
            for ld in self.loads:
                ld.washer_seen = True

        # 5. promote early-morning off-peak loads to night loads after 40 min
        for ld in self.loads:
            if (ld.kind is None and self.is_offpeak(ld.start) and not self.is_night(ld.start)
                    and 2000 <= ld.step_w <= 4500 and ts - ld.start >= 2400):
                self._set_night_kind(ld, "off-peak, steady 40+ min")

        for ld in self.loads:
            if ld.heater_candidate and ld.kind is None and ts - ld.start >= 600:
                ld.kind = "storage_heater"
                ld.reason = (f"night, lone +{ld.step_w/1000:.2f} kW step ≥ "
                             f"{self.cfg.heater_min_w/1000:.2f} kW, ran 10+ min")
                self.totals["storage_heater"] += ld.kwh

        # small unexplained night loads: their switch-off was missed, so stop them
        # taking a share of the heater's power
        for ld in list(self.loads):
            if (ld.kind is None and not ld.heater_candidate and ld.step_w < 2000
                    and self.is_night(ld.start) and ts - ld.start > 300):
                finished.append(self._end(ld, ts, ctx))

        # running loads must add up to what is measured; if they claim clearly more
        # for 45 s, a switch-off was missed: end the loads that best explain the gap
        finished += self._reconcile(ts, ctx)

        # 6. safety: close anything open too long
        for ld in list(self.loads):
            if ts - ld.start > self.cfg.max_load_h * 3600:
                finished.append(self._end(ld, ts, ctx, note="closed after 8 h"))

        # 7. back to idle: close everything
        if self.loads and self.level - self.base < self.cfg.step_min_w / 2:
            for ld in list(self.loads):
                finished.append(self._end(ld, ts, ctx))
        return finished

    def _reconcile(self, ts: float, ctx: Context) -> list[Event]:
        if not self.loads:
            self._mismatch_since = None
            return []
        excess = max(self.level - self.base, 0.0)
        total = sum(ld.nominal for ld in self.loads)
        gap = total - excess
        if gap <= max(600.0, 0.25 * total):
            self._mismatch_since = None
            return []
        if self._mismatch_since is None:
            self._mismatch_since = ts
            return []
        if ts - self._mismatch_since < 45:
            return []
        self._mismatch_since = None
        best = None
        for r in range(1, min(len(self.loads), 4) + 1):
            for combo in combinations(self.loads, r):
                err = abs(sum(ld.nominal for ld in combo) - gap)
                has_heater = any(ld.kind == "storage_heater" for ld in combo)
                key = (round(err / 250), has_heater, -max(ld.start for ld in combo))
                if best is None or key < best[0]:
                    best = (key, combo)
        out = [self._end(ld, ts, ctx, note="switch-off inferred from the totals")
               for ld in best[1]]
        if len(self.loads) == 1:
            self.loads[0].nominal = max(self.level - self.base, 1.0)
        return out

    # ---------- energy ----------
    def _allocate(self, dt: float) -> None:
        if not self.loads:
            return
        excess = max(self.level - self.base, 0.0)
        total_nom = sum(ld.nominal for ld in self.loads)
        for ld in self.loads:
            w = min(excess * ld.nominal / total_nom, ld.nominal * 1.15)
            ld.rate_w = w
            kwh = w * dt / 3_600_000
            ld.kwh += kwh
            if ld.kind in KINDS:
                self.totals[ld.kind] += kwh

    # ---------- steps ----------
    def _set_night_kind(self, ld: Load, why: str) -> None:
        if self._heater_running() and ld.kind is None:
            kind, r = "immersion", "on top of the storage heater"
        elif ld.step_w >= self.cfg.heater_min_w:
            kind, r = "storage_heater", f"step ≥ {self.cfg.heater_min_w/1000:.2f} kW"
        else:
            kind, r = "immersion", f"step < {self.cfg.heater_min_w/1000:.2f} kW"
        ld.kind = kind
        ld.reason = f"{why}, {r}"
        self.totals[kind] += ld.kwh             # book what was pending

    def _step_up(self, ts: float, d: float, ctx: Context) -> None:
        c = self.cfg
        # An unclassified load under 30 s old that gets stepped over was the start of
        # this step (or a blip just before it): fold it into one step from below.
        young = [ld for ld in self.loads if ld.kind is None and ts - ld.start < 30]
        for ld in young:
            self.loads.remove(ld)
            d += ld.nominal
        if self.is_night(ts) and d >= 2000:
            both = c.heater_w + 0.7 * c.immersion_w
            if d >= both and not self._heater_running():
                self._new_load(ts, c.heater_w, c.heater_w, "storage_heater",
                               f"night, +{d/1000:.2f} kW step = heater and immersion together")
                self._new_load(ts, d - c.heater_w, d - c.heater_w, "immersion",
                               f"night, +{d/1000:.2f} kW step = heater and immersion together")
            elif self._heater_running():
                self._new_load(ts, d, d, "immersion", "night, step on top of the storage heater")
            elif d >= c.heater_min_w:
                ld = self._new_load(ts, d, d, None, "")
                ld.heater_candidate = True     # confirmed as heater once it has run 10 min
            else:
                self._new_load(ts, d, d, "immersion",
                               f"night, lone +{d/1000:.2f} kW step < {c.heater_min_w/1000:.2f} kW")
        else:
            self._new_load(ts, d, d, None, "")

    def _step_down(self, ts: float, m: float, ctx: Context) -> list[Event]:
        if not self.loads:
            return []
        # subset of running loads whose sizes best explain the drop; ties -> newest
        # Ties go to the combo that keeps the storage heater running, then to the newest.
        best = None
        for r in range(1, min(len(self.loads), 4) + 1):
            for combo in combinations(self.loads, r):
                err = abs(sum(ld.nominal for ld in combo) - m)
                has_heater = any(ld.kind == "storage_heater" for ld in combo)
                newest = max(ld.start for ld in combo)
                key = (round(err / 250), has_heater, -newest)
                if best is None or key < best[0]:
                    best = (key, combo)
        combo = list(best[1])
        err = abs(sum(ld.nominal for ld in combo) - m)
        if err > max(600.0, 0.35 * m):
            return []                          # unexplained drop; leave loads running
        # A heater-sized load still running after the drop means the heater did not stop:
        # end a same-size top-up instead.
        survivors = [ld for ld in self.loads if ld not in combo]
        heater = next((ld for ld in combo if ld.kind == "storage_heater"), None)
        if (heater and survivors and self.level - self.base >= self.cfg.heater_min_w
                and not any(ld.kind == "storage_heater" for ld in survivors)):
            swap = max(survivors, key=lambda ld: ld.nominal)
            combo[combo.index(heater)] = swap
        out = [self._end(ld, ts, ctx) for ld in combo]
        if len(self.loads) == 1:               # re-measure the survivor
            self.loads[0].nominal = max(self.level - self.base, 1.0)
        return out

    # ---------- classification ----------
    def _end(self, ld: Load, ts: float, ctx: Context, note: str = "") -> Event:
        self.loads.remove(ld)
        dur_min = (ts - ld.start) / 60
        d = ld.step_w
        if ld.kind is None and ld.heater_candidate:
            kind, reason = "immersion", f"night, +{d/1000:.2f} kW for {dur_min:.1f} min — too short for the heater"
            self.totals[kind] += ld.kwh
        elif ld.kind is None:
            kind, reason = self._classify(ld.start, d, dur_min, ctx, ld.washer_seen)
            if kind in KINDS:
                self.totals[kind] += ld.kwh
            if kind == "cooking":
                self._last_cooking = ts
        else:
            kind, reason = ld.kind, ld.reason
        if note:
            reason = f"{reason}; {note}" if reason else note
        ev = Event(kind, ld.start, ts, d, ld.kwh if kind != "ignore" else 0.0, reason)
        self.events.append(ev)
        return ev

    def _classify(self, start: float, d: float, dur: float, ctx: Context,
                  washer_seen: bool = False) -> tuple[str, str]:
        c = self.cfg
        m = self._mins(start)
        near_cooking = start - self._last_cooking < 900
        mealtime = 690 <= m < 840 or 990 <= m < 1230
        kw = f"+{d/1000:.2f} kW"
        if d < c.step_min_w:
            return "ignore", f"{kw} — too small"
        if 500 <= d <= 1150 and 15 <= dur * 60 <= 600:
            t = f"{dur*60:.0f} s" if dur < 2 else f"{dur:.1f} min"
            return "towel_rail", f"{kw} for {t} — thermostat top-up"
        if self.is_night(start) and d < 2000 and dur > 2:
            return "ignore", f"night, {kw} for {dur:.0f} min — small and unexplained"
        if dur * 60 < c.min_load_s:
            return "ignore", f"{kw}, {dur*60:.0f} s — too small or short"
        if d >= c.shower_min_w:
            return "shower", f"{kw} ≥ {c.shower_min_w/1000:.1f} kW"
        if 1000 <= d < 2200 and dur <= 2:
            return "coffee", f"{kw} for {dur*60:.0f} s"
        if (self.is_offpeak(start) and 2300 <= d < c.heater_min_w and dur <= 30
                and not washer_seen):
            return "immersion", f"{kw} in off-peak hours — immersion cycling"
        if washer_seen and d <= 2600:
            return "washing", f"{kw} while the washer-dryer runs"
        if 2200 <= d <= 3800 and dur <= 6 and not near_cooking:
            return "kettle", f"{kw} for {dur:.1f} min"
        if (not ctx.washer_available and 1500 <= d <= 2600 and 8 <= dur <= 40
                and not mealtime and not near_cooking):
            return "washing", f"{kw} for {dur:.0f} min, washer offline, outside mealtimes"
        t = f"{dur*60:.0f} s" if dur < 2 else f"{dur:.0f} min"
        return "cooking", f"{kw} for {t}, matched nothing else"

    # ---------- views ----------
    def power_by_kind(self) -> dict[str, float]:
        out = {k: 0.0 for k in (*KINDS, "unclassified")}
        for ld in self.loads:
            out[ld.kind if ld.kind in KINDS else "unclassified"] += ld.rate_w
        return out

    def active(self) -> list[dict]:
        return [{
            "kind": ld.kind or "unclassified",
            "since": datetime.fromtimestamp(ld.start, self.tz).isoformat(timespec="seconds"),
            "step_w": int(ld.step_w),
            "now_w": int(ld.rate_w),
            "kwh": round(ld.kwh, 3),
            "reason": ld.reason,
        } for ld in self.loads]
