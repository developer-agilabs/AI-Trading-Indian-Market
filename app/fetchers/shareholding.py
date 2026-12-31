from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any

from app.fetchers.corporate_actions import _get_nse_session

logger = logging.getLogger(__name__)


def _to_pct(val: str | None) -> float:
    if not val:
        return 0.0
    try:
        return round(float(str(val).strip()) * 100.0, 2)
    except ValueError:
        return 0.0


def _to_float(val: str | None) -> float:
    if not val:
        return 0.0
    try:
        return round(float(str(val).strip()), 2)
    except ValueError:
        return 0.0


def _parse_xbrl_shareholding(xml_bytes: bytes) -> dict[str, Any]:
    """Parse official SEBI Shareholding Pattern XBRL XML from NSE Archives."""
    root = ET.fromstring(xml_bytes)

    pct_map: dict[str, float] = {}
    pledge_pct: float | None = None
    pledge_shares: int = 0
    total_shares: int = 0

    for el in root.iter():
        if not el.text or not el.text.strip():
            continue
        local = el.tag.split("}")[-1]
        ctx = el.attrib.get("contextRef", "")
        if not ctx.endswith("_ContextI"):
            continue
        key = ctx[:-9]  # strip '_ContextI'

        if local == "ShareholdingAsAPercentageOfTotalNumberOfShares":
            pct_map[key] = _to_pct(el.text)
        elif local in (
            "EncumberedSharesHeldAsPercentageOfTotalNumberOfShares",
            "EncumberedShareUnderPledgedAsPercentageOfTotalNumberOfShares",
        ) and key == "ShareholdingOfPromoterAndPromoterGroup":
            pledge_pct = _to_pct(el.text)
        elif local in ("NumberOfSharesEncumbered", "NumberOfSharesEncumberedUnderPledged") and key == "ShareholdingOfPromoterAndPromoterGroup":
            try:
                pledge_shares = int(float(el.text.strip()))
            except ValueError:
                pass
        elif local == "NumberOfShares" and key == "ShareholdingPattern":
            try:
                total_shares = int(float(el.text.strip()))
            except ValueError:
                pass

    promoter = pct_map.get("ShareholdingOfPromoterAndPromoterGroup", 0.0)
    fii = pct_map.get("InstitutionsForeign", 0.0)
    dii = pct_map.get("InstitutionsDomestic", 0.0)
    non_inst = pct_map.get("NonInstitutions", 0.0)
    emp_trust = pct_map.get("EmployeeBenefitsTrusts", 0.0)
    govt = pct_map.get("Governments", 0.0)

    # DII detailed breakdown
    mf = pct_map.get("MutualFundsOrUTI", 0.0)
    insurance = pct_map.get("InsuranceCompanies", 0.0)
    banks = pct_map.get("Banks", 0.0)
    aifs = pct_map.get("AlternativeInvestmentFunds", 0.0)
    pension = pct_map.get("ProvidentFundsOrPensionFunds", 0.0)
    nbfc = pct_map.get("NBFCsRegisteredWithRBI", 0.0)
    other_dii = pct_map.get("OtherInstitutionsDomestic", 0.0)

    # Public / Non-Institution breakdown (Retail Individuals vs Bodies Corporate / NRIs / Directors / etc.)
    bodies_corp = pct_map.get("BodiesCorporate", 0.0)
    nris = pct_map.get("NonResidentIndians", 0.0)
    foreign_nat = pct_map.get("ForeignNationals", 0.0)
    directors_kmp = round(pct_map.get("DirectorsAndDirectorsRelatives", 0.0) + pct_map.get("KeyManagerialPersonnel", 0.0), 2)
    iepf = pct_map.get("InvestorEducationAndProtectionFund", 0.0)
    other_non_inst = pct_map.get("OtherNonInstitutions", 0.0)

    known_non_retail = bodies_corp + nris + foreign_nat + directors_kmp + iepf + other_non_inst
    retail_ind = round(max(0.0, non_inst - known_non_retail), 2)

    # Ensure promoter pledge is 0.0 (not None) if promoter > 0 and no encumbrance tag emitted
    if pledge_pct is None and promoter > 0:
        pledge_pct = 0.0

    return {
        "promoter": promoter,
        "fii": fii,
        "dii": dii,
        "public_retail": non_inst,
        "employee_trusts": emp_trust,
        "government": govt,
        "pledge_pct": pledge_pct,
        "pledge_shares": pledge_shares,
        "total_shares": total_shares,
        "breakdown": {
            "mutual_funds": mf,
            "insurance": insurance,
            "banks": banks,
            "pension_funds": pension,
            "aifs": aifs,
            "nbfcs": nbfc,
            "other_dii": other_dii,
            "retail_individuals": retail_ind,
            "bodies_corporate": bodies_corp,
            "nris": nris,
            "directors_kmp": directors_kmp,
            "iepf": iepf,
            "foreign_nationals": foreign_nat,
            "other_non_inst": other_non_inst,
        },
    }


def fetch_nse_shareholding(symbol: str) -> dict[str, Any] | None:
    """
    Fetch official quarterly shareholding composition (Promoter, FII, DII, Mutual Funds,
    Insurance, Retail/Public, Pledge %) + 6-quarter Promoter vs Public trend from NSE.
    """
    clean = symbol.strip().upper().replace(".NS", "").replace(".BO", "")
    url = f"https://www.nseindia.com/api/corporate-share-holdings-master?index=equities&symbol={clean}"

    try:
        sess = _get_nse_session()
        resp = sess.get(url, timeout=12)
        if resp.status_code in (401, 403):
            from app.fetchers import corporate_actions as ca_mod
            ca_mod._nse_session_ts = 0.0
            sess = _get_nse_session()
            resp = sess.get(url, timeout=12)
        if resp.status_code != 200:
            logger.debug("NSE shareholding master HTTP %s for %s", resp.status_code, clean)
            return None

        rows = resp.json()
        if not isinstance(rows, list) or not rows:
            return None

        latest = rows[0]
        xbrl_url = latest.get("xbrl")
        parsed: dict[str, Any] = {}
        source = "NSE Shareholding (Summary)"

        if xbrl_url:
            try:
                xr = sess.get(xbrl_url, timeout=18)
                if xr.status_code == 200 and xr.content:
                    parsed = _parse_xbrl_shareholding(xr.content)
                    source = "NSE SEBI XBRL"
            except Exception as exc:
                logger.debug("XBRL parse failed for %s (%s): %s", clean, xbrl_url, exc)

        # Fallback to master JSON summary if XBRL unavailable
        if not parsed:
            prom = _to_float(latest.get("pr_and_prgrp"))
            pub = _to_float(latest.get("public_val"))
            emp = _to_float(latest.get("employeeTrusts"))
            parsed = {
                "promoter": prom,
                "fii": None,
                "dii": None,
                "public_retail": pub,
                "employee_trusts": emp,
                "government": 0.0,
                "pledge_pct": None,
                "pledge_shares": 0,
                "total_shares": 0,
                "breakdown": {},
            }

        history = []
        for r in rows[:6]:
            history.append({
                "date": r.get("date"),
                "promoter": _to_float(r.get("pr_and_prgrp")),
                "public": _to_float(r.get("public_val")),
                "employee_trusts": _to_float(r.get("employeeTrusts")),
            })

        return {
            **parsed,
            "quarter_date": latest.get("date"),
            "filed_date": latest.get("submissionDate"),
            "remarks": (latest.get("remarksWeb") or "").strip()[:600],
            "history": history,
            "source": source,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
    except Exception as exc:
        logger.debug("NSE shareholding failed for %s: %s", clean, exc)
        return None
