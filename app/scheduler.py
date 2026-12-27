from __future__ import annotations

import logging
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.db import (
    create_scheduler_log,
    finish_scheduler_log,
    get_all_stocks,
    get_scheduler_logs,
    get_scheduler_settings,
    get_setting,
    set_setting,
)
from app.fetchers.technicals import clear_chart_cache
from app.scanner import scan_manager

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
_FIRED_KEY = "scheduler_fired_slots"
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _now_ist() -> datetime:
    return datetime.now(IST)


def _normalize_hhmm(raw: str) -> str | None:
    s = (raw or "").strip()
    if not s:
        return None
    parts = s.split(":")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        hh, mm = int(parts[0]), int(parts[1])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return f"{hh:02d}:{mm:02d}"
    return s if _TIME_RE.match(s) else None


def normalize_scheduler_config(raw: dict[str, Any]) -> dict[str, Any]:
    cfg = get_scheduler_settings()
    if "enabled" in raw:
        cfg["enabled"] = bool(raw["enabled"])
    if "intraday_enabled" in raw:
        cfg["intraday_enabled"] = bool(raw["intraday_enabled"])
    if "daily_enabled" in raw:
        cfg["daily_enabled"] = bool(raw["daily_enabled"])
    if "daily_market_days_only" in raw:
        cfg["daily_market_days_only"] = bool(raw["daily_market_days_only"])
    if "clear_chart_cache" in raw:
        cfg["clear_chart_cache"] = bool(raw["clear_chart_cache"])
    if "target" in raw and isinstance(raw["target"], str):
        t = raw["target"].strip().lower()
        if t in ("tracked", "starter", "nifty50", "nifty100", "nifty200", "nifty500", "midcap150", "smallcap250"):
            cfg["target"] = t
    if "intraday_times" in raw and isinstance(raw["intraday_times"], list):
        times = []
        for x in raw["intraday_times"]:
            norm = _normalize_hhmm(str(x))
            if norm and norm not in times:
                times.append(norm)
        cfg["intraday_times"] = sorted(times)
    if "daily_time" in raw and isinstance(raw["daily_time"], str):
        norm = _normalize_hhmm(raw["daily_time"])
        if norm:
            cfg["daily_time"] = norm
    if "holidays" in raw and isinstance(raw["holidays"], list):
        hols = []
        for h in raw["holidays"]:
            ds = str(h).strip()
            if re.match(r"^\d{4}-\d{2}-\d{2}$", ds) and ds not in hols:
                hols.append(ds)
        cfg["holidays"] = sorted(hols)
    if "hook_token" in raw and raw["hook_token"] is not None:
        tok = str(raw["hook_token"]).strip()
        if not tok.startswith("••••"):
            cfg["hook_token"] = tok
    return cfg


def is_market_open_day(d: date, holidays: list[str] | set[str]) -> bool:
    if d.weekday() >= 5:  # Saturday=5, Sunday=6
        return False
    return d.isoformat() not in set(holidays)


def is_market_open_now(now_ist: datetime, holidays: list[str] | set[str]) -> bool:
    if not is_market_open_day(now_ist.date(), holidays):
        return False
    mins = now_ist.hour * 60 + now_ist.minute
    # NSE/BSE regular equity hours: 09:15 to 15:30 IST
    return (9 * 60 + 15) <= mins <= (15 * 60 + 30)


def _slots_for_date(d: date, cfg: dict[str, Any]) -> list[dict[str, str]]:
    """Return sorted scheduled slots for a given calendar date."""
    holidays = set(cfg.get("holidays") or [])
    market_day = is_market_open_day(d, holidays)
    slots: list[dict[str, str]] = []

    if cfg.get("intraday_enabled") and market_day:
        for t in (cfg.get("intraday_times") or []):
            norm = _normalize_hhmm(t)
            if norm:
                slots.append({
                    "time": norm,
                    "kind": "intraday",
                    "label": f"Intraday {norm}",
                    "slot_key": f"{d.isoformat()}_intraday_{norm}",
                })

    if cfg.get("daily_enabled"):
        if not cfg.get("daily_market_days_only") or market_day:
            norm = _normalize_hhmm(cfg.get("daily_time") or "16:00") or "16:00"
            slots.append({
                "time": norm,
                "kind": "daily",
                "label": f"Daily {norm}",
                "slot_key": f"{d.isoformat()}_daily_{norm}",
            })

    slots.sort(key=lambda x: (x["time"], x["kind"]))
    return slots


def _fmt_hhmm_12h(hhmm: str) -> str:
    hh, mm = int(hhmm[:2]), int(hhmm[3:5])
    suffix = "AM" if hh < 12 else "PM"
    h12 = hh % 12 or 12
    return f"{h12}:{mm:02d} {suffix}"


def _compute_next_run(now_ist: datetime, cfg: dict[str, Any], fired: dict[str, str]) -> dict[str, Any] | None:
    if not cfg.get("enabled"):
        return None
    for offset in range(15):
        d = now_ist.date() + timedelta(days=offset)
        for slot in _slots_for_date(d, cfg):
            hh, mm = int(slot["time"][:2]), int(slot["time"][3:5])
            slot_dt = datetime(d.year, d.month, d.day, hh, mm, tzinfo=IST)
            if slot_dt <= now_ist:
                continue
            if slot["slot_key"] in fired:
                continue
            label_day = "Today" if offset == 0 else ("Tomorrow" if offset == 1 else d.strftime("%a %d %b"))
            return {
                "at_iso": slot_dt.isoformat(timespec="seconds"),
                "slot_key": slot["slot_key"],
                "kind": slot["kind"],
                "time": slot["time"],
                "display": f"{label_day}, {_fmt_hhmm_12h(slot['time'])} IST ({slot['kind'].title()})",
                "in_minutes": max(1, int((slot_dt - now_ist).total_seconds() // 60)),
            }
    return None


class RefreshScheduler:
    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_tick_at: str | None = None
        self._active_log_id: int | None = None

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._loop, name="RefreshScheduler", daemon=True)
            self._thread.start()
            logger.info("RefreshScheduler started (IST market-open 3x intraday + daily)")

    def stop(self) -> None:
        self._stop_event.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=3.0)

    def _get_fired(self) -> dict[str, str]:
        data = get_setting(_FIRED_KEY, {})
        if not isinstance(data, dict):
            return {}
        # Prune entries older than 7 days
        cutoff = (_now_ist().date() - timedelta(days=7)).isoformat()
        return {k: v for k, v in data.items() if k[:10] >= cutoff}

    def _mark_fired(self, slot_key: str, status: str) -> None:
        with self._lock:
            fired = self._get_fired()
            fired[slot_key] = status
            set_setting(_FIRED_KEY, fired)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._tick()
            except Exception as exc:
                logger.exception("RefreshScheduler tick error: %s", exc)
            self._stop_event.wait(20.0)

    def _tick(self) -> None:
        now = _now_ist()
        self._last_tick_at = now.isoformat(timespec="seconds")
        cfg = get_scheduler_settings()
        if not cfg.get("enabled"):
            return

        fired = self._get_fired()
        today_slots = _slots_for_date(now.date(), cfg)

        for slot in today_slots:
            if slot["slot_key"] in fired:
                continue
            hh, mm = int(slot["time"][:2]), int(slot["time"][3:5])
            slot_dt = datetime(now.year, now.month, now.day, hh, mm, tzinfo=IST)
            delta_sec = (now - slot_dt).total_seconds()
            # Trigger within a 2-minute window of the scheduled minute
            if 0 <= delta_sec < 120:
                self._mark_fired(slot["slot_key"], "triggered")
                logger.info("Scheduler firing slot %s (%s)", slot["slot_key"], slot["label"])
                self.trigger_refresh(
                    trigger_type=f"scheduled_{slot['kind']}",
                    slot_label=slot["label"],
                    slot_key=slot["slot_key"],
                )
                break

    def trigger_refresh(
        self,
        trigger_type: str = "on_demand",
        slot_label: str | None = None,
        slot_key: str | None = None,
        target_override: str | None = None,
    ) -> dict[str, Any]:
        cfg = get_scheduler_settings()
        target = (target_override or cfg.get("target") or "tracked").strip().lower()
        label = slot_label or f"On-Demand ({_now_ist().strftime('%d %b %H:%M IST')})"

        symbols: list[str] | None = None
        if target == "tracked":
            stocks = get_all_stocks(include_history=False)
            symbols = [s["symbol"] for s in stocks]
            if not symbols:
                msg = "No tracked stocks found in database to refresh."
                log_id = create_scheduler_log(trigger_type, label, target, 0, status="skipped", message=msg)
                finish_scheduler_log(log_id, 0, 0, "skipped", message=msg)
                return {"started": False, "status": "skipped", "reason": msg, "log_id": log_id}
            res = scan_manager.start_universe_scan(symbols=symbols)
        else:
            res = scan_manager.start_universe_scan(universe=target)

        if not res.get("started"):
            msg = res.get("reason") or "Another scan is already running."
            log_id = create_scheduler_log(trigger_type, label, target, 0, status="skipped", message=msg)
            finish_scheduler_log(log_id, 0, 0, "skipped", message=msg)
            if slot_key:
                self._mark_fired(slot_key, "skipped")
            return {"started": False, "status": "skipped", "reason": msg, "log_id": log_id}

        total = int(res.get("total") or 0)
        log_id = create_scheduler_log(
            trigger_type,
            label,
            target,
            total_symbols=total,
            status="running",
            message="Refreshing fundamentals, corporate actions & scores",
        )
        self._active_log_id = log_id

        # Watch the background scan so scheduler_logs captures final outcome & invalidates chart cache
        clear_cache = bool(cfg.get("clear_chart_cache", True))
        threading.Thread(
            target=self._watch_scan_completion,
            args=(log_id, slot_key, clear_cache),
            daemon=True,
        ).start()

        return {
            "started": True,
            "status": "running",
            "log_id": log_id,
            "trigger_type": trigger_type,
            "slot_label": label,
            "target": target,
            "total": total,
        }

    def _watch_scan_completion(self, log_id: int, slot_key: str | None, clear_cache: bool) -> None:
        while True:
            time.sleep(2.0)
            st = scan_manager.get_status()
            if not st.get("running"):
                cleared = clear_chart_cache() if clear_cache else 0
                succ = int(st.get("succeeded") or 0)
                fail = int(st.get("failed") or 0)
                tot = int(st.get("total") or (succ + fail))
                final_status = "completed" if succ > 0 or fail == 0 else "failed"
                msg = f"Completed: {succ}/{tot} ok, {fail} failed"
                if clear_cache:
                    msg += f" · cleared {cleared} cached chart(s)"
                finish_scheduler_log(log_id, succ, fail, final_status, message=msg, total_symbols=tot)
                if slot_key:
                    self._mark_fired(slot_key, final_status)
                if self._active_log_id == log_id:
                    self._active_log_id = None
                break

    def get_status(self) -> dict[str, Any]:
        now = _now_ist()
        cfg = get_scheduler_settings()
        holidays = cfg.get("holidays") or []
        fired = self._get_fired()
        market_day = is_market_open_day(now.date(), holidays)
        market_open = is_market_open_now(now, holidays)

        today_slots = []
        for s in _slots_for_date(now.date(), cfg):
            hh, mm = int(s["time"][:2]), int(s["time"][3:5])
            slot_dt = datetime(now.year, now.month, now.day, hh, mm, tzinfo=IST)
            st = fired.get(s["slot_key"])
            if not st:
                st = "pending" if slot_dt > now else "missed"
            today_slots.append({
                "time": s["time"],
                "display_time": _fmt_hhmm_12h(s["time"]),
                "kind": s["kind"],
                "label": s["label"],
                "status": st,
            })

        # Mask hook token before returning
        tok = cfg.get("hook_token") or ""
        masked_cfg = dict(cfg)
        masked_cfg["hook_token_set"] = bool(tok)
        masked_cfg["hook_token"] = f"••••{tok[-4:]}" if len(tok) >= 6 else ("••••" if tok else "")

        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "now_ist": now.isoformat(timespec="seconds"),
            "now_display": now.strftime("%a %d %b %Y, %I:%M %p IST"),
            "last_tick_at": self._last_tick_at,
            "is_market_open_day": market_day,
            "is_market_open_now": market_open,
            "market_status_label": (
                "Market Open" if market_open else ("Market Closed (Open Day)" if market_day else ("Holiday / Closed" if now.weekday() < 5 else "Weekend (Closed)"))
            ),
            "next_run": _compute_next_run(now, cfg, fired),
            "today_slots": today_slots,
            "config": masked_cfg,
            "recent_logs": get_scheduler_logs(20),
            "scan_running": bool(scan_manager.get_status().get("running")),
        }


refresh_scheduler = RefreshScheduler()
