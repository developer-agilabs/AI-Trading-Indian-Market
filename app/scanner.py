from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from app.config import SCAN_MAX_WORKERS, SCAN_REQUEST_DELAY_SEC
from app.db import (
    create_scan_history,
    finish_scan_history,
    get_all_stocks,
    get_weights,
    upsert_stock,
    utc_now_iso,
)
from app.fetchers.yfinance_fetcher import fetch_stock_yfinance
from app.scoring import score_stock
from app.universe import fetch_universe

logger = logging.getLogger(__name__)


class ScanManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.state: dict[str, Any] = {
            "running": False,
            "universe": None,
            "total": 0,
            "completed": 0,
            "succeeded": 0,
            "failed": 0,
            "current_symbol": None,
            "started_at": None,
            "finished_at": None,
            "errors": [],
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            s = dict(self.state)
            s["errors"] = list(self.state["errors"][-15:])
            s["progress_pct"] = round((s["completed"] / s["total"]) * 100.0, 1) if s["total"] > 0 else 0.0
            return s

    def stop(self) -> bool:
        with self._lock:
            if not self.state["running"]:
                return False
            self._stop_event.set()
            return True

    def start_universe_scan(
        self,
        universe: str = "nifty500",
        symbols: list[str] | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self.state["running"]:
                return {"started": False, "reason": "A scan is already running.", "status": dict(self.state)}
            self._stop_event.clear()

            if symbols:
                targets = [{"symbol": s.strip().upper().replace(".NS", "").replace(".BO", ""), "name": s.strip().upper(), "sector": ""} for s in symbols if s.strip()]
                label = f"custom ({len(targets)})"
            else:
                targets = fetch_universe(universe)
                label = universe
            if limit and limit > 0:
                targets = targets[:limit]

            self.state = {
                "running": True,
                "universe": label,
                "total": len(targets),
                "completed": 0,
                "succeeded": 0,
                "failed": 0,
                "current_symbol": None,
                "started_at": utc_now_iso(),
                "finished_at": None,
                "errors": [],
            }

        self._thread = threading.Thread(target=self._run_worker, args=(targets, label), daemon=True)
        self._thread.start()
        return {"started": True, "universe": label, "total": len(targets)}

    def _run_worker(self, targets: list[dict[str, str]], label: str) -> None:
        scan_id = create_scan_history(label, len(targets))
        weights = get_weights()
        succeeded = 0
        failed = 0
        status = "completed"

        def process_one(item: dict[str, str]) -> tuple[str, bool, str | None]:
            if self._stop_event.is_set():
                return item["symbol"], False, "cancelled"
            sym = item["symbol"]
            time.sleep(SCAN_REQUEST_DELAY_SEC)
            try:
                data = fetch_stock_yfinance(sym, universe_name=label)
                if not data:
                    return sym, False, "No data returned"
                if not data.get("name") and item.get("name"):
                    data["name"] = item["name"]
                if not data.get("sector") and item.get("sector"):
                    data["sector"] = item["sector"]
                data["last_fetched_at"] = utc_now_iso()
                # Merge with existing Screener fields by upserting raw data first, then rescoring merged record
                upsert_stock(data, preserve_existing_non_null=True)
                from app.db import get_stock
                merged = get_stock(sym, include_history=False)
                if merged:
                    scores = score_stock(merged, weights=weights)
                    scores["symbol"] = sym
                    upsert_stock(scores, preserve_existing_non_null=True)
                return sym, True, None
            except Exception as exc:
                return sym, False, str(exc)[:180]

        max_workers = max(1, min(SCAN_MAX_WORKERS, len(targets)))
        try:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {executor.submit(process_one, t): t["symbol"] for t in targets}
                for fut in as_completed(futures):
                    if self._stop_event.is_set():
                        status = "stopped"
                        for pending in futures:
                            pending.cancel()
                        break
                    sym, ok, err = fut.result()
                    with self._lock:
                        self.state["completed"] += 1
                        self.state["current_symbol"] = sym
                        if ok:
                            succeeded += 1
                            self.state["succeeded"] = succeeded
                        else:
                            failed += 1
                            self.state["failed"] = failed
                            if err and err != "cancelled":
                                self.state["errors"].append(f"{sym}: {err}")
        except Exception as exc:
            logger.exception("Scan worker crashed: %s", exc)
            status = "failed"
        finally:
            finish_scan_history(scan_id, succeeded, failed, status=status)
            try:
                from app.search_index import invalidate_search_index
                invalidate_search_index()
            except Exception:
                pass
            with self._lock:
                self.state["running"] = False
                self.state["finished_at"] = utc_now_iso()
                self.state["current_symbol"] = None


def rescore_all_stocks() -> int:
    weights = get_weights()
    stocks = get_all_stocks(include_history=False)
    for s in stocks:
        scores = score_stock(s, weights=weights)
        scores["symbol"] = s["symbol"]
        upsert_stock(scores, preserve_existing_non_null=True)
    return len(stocks)


scan_manager = ScanManager()
