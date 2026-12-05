"""Point-in-time (filed <= ref_date) US-GAAP YTD de-cumulation, IFRS 16 lease normalization, and split-invariant market cap."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import math
from typing import Any, Callable, Dict, List, Optional, Tuple

SINGLE_QUARTER_MIN_DAYS = 70
SINGLE_QUARTER_MAX_DAYS = 119

OCF_GAAP_TAGS: Tuple[str, ...] = (
    "NetCashProvidedByUsedInOperatingActivities",
    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
)
CAPEX_GAAP_TAGS: Tuple[str, ...] = (
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
)
OPERATING_INCOME_GAAP_TAGS: Tuple[str, ...] = (
    "OperatingIncomeLoss",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
)
DEPRECIATION_GAAP_TAGS: Tuple[str, ...] = ("DepreciationDepletionAndAmortization", "DepreciationAndAmortization")
CASH_GAAP_TAGS: Tuple[str, ...] = (
    "CashAndCashEquivalentsAtCarryingValue",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    "CashCashEquivalentsAndShortTermInvestments",
)
DEBT_LONG_GAAP_TAGS: Tuple[str, ...] = (
    "LongTermDebtNoncurrent",
    "LongTermDebt",
    "LongTermDebtAndCapitalLeaseObligations",
    "SeniorNotes",
    "SeniorLongTermNotes",
    "OtherLongTermDebtNoncurrent",
    "DebtInstrumentCarryingAmount",
)
DEBT_SHORT_GAAP_TAGS: Tuple[str, ...] = (
    "LongTermDebtCurrent",
    "DebtCurrent",
    "ShortTermBorrowings",
    "NotesPayableCurrent",
    "CommercialPaper",
)
CONVERTIBLE_DEBT_TAGS: Tuple[str, ...] = (
    "ConvertibleDebtNoncurrent",
    "ConvertibleLongTermNotesPayable",
    "ConvertibleNotesPayable",
    "ConvertibleDebtCurrent",
    "ConvertibleDebt",
)
DEI_SHARE_TAGS: Tuple[str, ...] = ("EntityCommonStockSharesOutstanding",)
DEI_PUBLIC_FLOAT_TAGS: Tuple[str, ...] = ("EntityPublicFloat",)
GAAP_SHARE_TAGS: Tuple[str, ...] = (
    "CommonStockSharesOutstanding",
    "WeightedAverageNumberOfDilutedSharesOutstanding",
)
VALID_XBRL_FORMS: frozenset[str] = frozenset(
    {"10-Q", "10-K", "10-Q/A", "10-K/A", "8-K", "20-F", "20-F/A", "40-F", "40-F/A", "6-K", "6-K/A"}
)


def _parse_iso_date(raw: Any) -> Optional[date]:
    if not raw or isinstance(raw, bool) or not isinstance(raw, str):
        return None
    try:
        return datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _finite_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool) or type(val).__name__ in ("bool", "bool_"):
        return None
    try:
        fv = float(val)
        return fv if math.isfinite(fv) else None
    except (TypeError, ValueError):
        return None


def _clean_pos_float(val: Any) -> Optional[float]:
    fv = _finite_float(val)
    return fv if (fv is not None and fv > 0.0) else None


def iter_pit_flow_facts(
    taxonomy_dict: Dict[str, Any],
    tag_candidates: Tuple[str, ...],
    ref_date: date,
    *,
    unit: str = "USD",
) -> List[Dict[str, Any]]:
    """Extract strictly point-in-time (`filed <= ref_date`) duration facts across candidate XBRL tags."""
    deduped: Dict[Tuple[str, date, date], Dict[str, Any]] = {}
    for tag_idx, tag in enumerate(tag_candidates):
        node = taxonomy_dict.get(tag)
        units = node.get("units") if isinstance(node, dict) else None
        rows = units.get(unit) if isinstance(units, dict) else None
        if not isinstance(rows, list):
            continue
        for item in rows:
            if not isinstance(item, dict):
                continue
            form = str(item.get("form") or "").upper().strip()
            if form and form not in VALID_XBRL_FORMS:
                continue
            s_dt, e_dt, f_dt = _parse_iso_date(item.get("start")), _parse_iso_date(item.get("end")), _parse_iso_date(item.get("filed"))
            val = _finite_float(item.get("val"))
            if not s_dt or not e_dt or not f_dt or f_dt > ref_date or val is None:
                continue
            dur = (e_dt - s_dt).days
            if 70 <= dur <= 380:
                key = (tag, s_dt, e_dt)
                prev = deduped.get(key)
                if prev is None or f_dt >= prev["filed"]:
                    deduped[key] = {
                        "tag": tag,
                        "tag_rank": -tag_idx,
                        "start": s_dt,
                        "end": e_dt,
                        "filed": f_dt,
                        "duration_days": dur,
                        "val": val,
                        "form": form or "10-Q",
                    }
    out = list(deduped.values())
    out.sort(key=lambda x: (x["end"], x["filed"], x["tag_rank"], -abs(x["duration_days"] - 90)), reverse=True)
    return out


def resolve_single_quarter_flow(
    anchor_rec: Dict[str, Any],
    all_facts: List[Dict[str, Any]],
) -> Tuple[float, date, date, int, bool]:
    """De-cumulate Q2 (180d) or Q3 (270d) YTD XBRL cash-flow facts against the prior YTD window (`was_decumulated`)."""
    t_start, t_end, t_dur, t_val = anchor_rec["start"], anchor_rec["end"], int(anchor_rec["duration_days"]), float(anchor_rec["val"])
    t_tag = str(anchor_rec.get("tag") or "")

    if SINGLE_QUARTER_MIN_DAYS <= t_dur <= SINGLE_QUARTER_MAX_DAYS:
        return t_val, t_start, t_end, t_dur, False

    # Prefer an explicit standalone 3-month fact for the same period end if available
    standalone = [
        f
        for f in all_facts
        if str(f.get("tag") or "") == t_tag
        and abs((f["end"] - t_end).days) <= 5
        and SINGLE_QUARTER_MIN_DAYS <= int(f["duration_days"]) <= SINGLE_QUARTER_MAX_DAYS
    ]
    if standalone:
        standalone.sort(key=lambda x: (x["filed"], -abs(int(x["duration_days"]) - 91)), reverse=True)
        sq = standalone[0]
        return float(sq["val"]), sq["start"], sq["end"], int(sq["duration_days"]), False

    # Otherwise subtract prior YTD window sharing the fiscal-year start date (e.g. 9m - 6m = Q3)
    prev_ytd_cands = [
        f
        for f in all_facts
        if str(f.get("tag") or "") == t_tag
        and f["end"] < t_end
        and abs((f["start"] - t_start).days) <= 5
        and 65 <= (t_dur - int(f["duration_days"])) <= 120
    ]
    if prev_ytd_cands:
        prev_ytd_cands.sort(key=lambda f: (f["filed"], -abs((t_dur - int(f["duration_days"])) - 91)), reverse=True)
        prev = prev_ytd_cands[0]
        q_val = t_val - float(prev["val"])
        q_start = prev["end"] + timedelta(days=1)
        q_dur = max(SINGLE_QUARTER_MIN_DAYS, (t_end - q_start).days)
        return q_val, q_start, t_end, q_dur, True

    return t_val, t_start, t_end, t_dur, False


def extract_pit_instant_max(
    taxonomy_dict: Dict[str, Any],
    tag_candidates: Tuple[str, ...],
    target_end: date,
    ref_date: date,
    *,
    unit: str = "USD",
    max_drift_days: int = 95,
) -> Optional[float]:
    """Return max PIT (`filed <= ref_date`) balance-sheet value across tags (defeats `LongTermDebt=0` shadowing `SeniorNotes`)."""
    vals: List[float] = []
    for tag in tag_candidates:
        node = taxonomy_dict.get(tag)
        units = node.get("units") if isinstance(node, dict) else None
        rows = units.get(unit) if isinstance(units, dict) else None
        if not isinstance(rows, list):
            continue
        best: Optional[Tuple[int, date, float]] = None
        for item in rows:
            if not isinstance(item, dict):
                continue
            e_dt, f_dt, val = _parse_iso_date(item.get("end")), _parse_iso_date(item.get("filed")), _finite_float(item.get("val"))
            if e_dt and f_dt and f_dt <= ref_date and val is not None and abs((e_dt - target_end).days) <= max_drift_days:
                cand = (-abs((e_dt - target_end).days), f_dt, val)
                if best is None or cand >= best:
                    best = cand
        if best is not None:
            vals.append(best[2])
    return max(vals) if vals else None


def compute_ifrs16_ocf_adjustment(
    *,
    raw_ocf: float,
    lease_principal_financing: float = 0.0,
    total_cash_outflow_for_leases: float = 0.0,
    interest_paid_financing: float = 0.0,
    lease_interest_expense: float = 0.0,
) -> Dict[str, float]:
    """Normalize IAS 7 / IFRS 16 Operating Cash Flow to US-GAAP comparability without double-deducting lease rent.

    Under IFRS 16 / IAS 7, principal lease repayments and optional interest paid are classified in Financing
    activities rather than Operating activities, inflating raw IFRS OCF on lease-heavy issuers.
    When `lease_principal_financing > 0`, deduct `lease_principal_financing + interest_paid_financing`
    (never `max(lease_fin, CashOutflowForLeases)`, because `CashOutflowForLeases` under IFRS 16.53(g)
    already includes short-term and variable lease rent expensed inside `raw_ocf`).
    """
    l_fin = max(0.0, float(lease_principal_financing))
    l_tot = max(0.0, float(total_cash_outflow_for_leases))
    i_fin = max(0.0, float(interest_paid_financing))
    l_int = max(0.0, float(lease_interest_expense))

    if l_fin > 0.0:
        deduction = l_fin + i_fin
    elif l_tot > 0.0:
        deduction = l_tot + (max(0.0, i_fin - l_int) if l_int > 0.0 else 0.0)
    else:
        deduction = i_fin

    return {
        "raw_ocf": round(float(raw_ocf), 2),
        "ifrs16_deduction": round(deduction, 2),
        "gaap_comparable_ocf": round(float(raw_ocf) - deduction, 2),
    }


def _latest_pit_fact(
    taxonomy_dict: Dict[str, Any],
    tags: Tuple[str, ...],
    unit_lower: str,
    ref_date: date,
    max_age_days: int,
    min_val: float,
) -> Optional[Tuple[float, date, date]]:
    best: Optional[Tuple[date, date, int, float]] = None
    for idx, tag in enumerate(tags):
        node = taxonomy_dict.get(tag)
        units = node.get("units") if isinstance(node, dict) else None
        if not isinstance(units, dict):
            continue
        for uk, rows in units.items():
            if str(uk).lower() != unit_lower or not isinstance(rows, list):
                continue
            for item in rows:
                if not isinstance(item, dict):
                    continue
                e_dt, f_dt, val = _parse_iso_date(item.get("end")), _parse_iso_date(item.get("filed")), _clean_pos_float(item.get("val"))
                if not e_dt or not f_dt or val is None or val < min_val:
                    continue
                if f_dt > ref_date or e_dt > f_dt or (ref_date - f_dt).days > max_age_days:
                    continue
                cand = (e_dt, f_dt, -idx, val)
                if best is None or cand[:3] > best[:3]:
                    best = cand
    return (best[3], best[0], best[1]) if best is not None else None


def extract_pit_fundamentals(
    companyfacts: Dict[str, Any],
    *,
    ref_date: date,
    price_adj_ref: Optional[float] = None,
    close_lookup_fn: Optional[Callable[[str], Optional[float]]] = None,
    max_age_days: int = 195,
) -> Optional[Dict[str, Any]]:
    """Compute leak-free (`filed <= ref_date`) de-cumulated Q-OCF/FCF, total debt, and split-invariant Market Cap."""
    facts_root = companyfacts.get("facts") if isinstance(companyfacts, dict) else None
    if not isinstance(facts_root, dict):
        return None
    gaap = facts_root.get("us-gaap") if isinstance(facts_root.get("us-gaap"), dict) else {}
    dei = facts_root.get("dei") if isinstance(facts_root.get("dei"), dict) else {}

    # 1. De-cumulated single-quarter OCF
    ocf_facts = [f for f in iter_pit_flow_facts(gaap, OCF_GAAP_TAGS, ref_date) if (ref_date - f["filed"]).days <= max_age_days]
    q_ocf: Optional[float] = None
    was_decumulated = False
    period_end = ref_date
    if ocf_facts:
        q_val, _, q_end, _, was_decumulated = resolve_single_quarter_flow(ocf_facts[0], ocf_facts)
        q_ocf = round(q_val, 2)
        period_end = q_end

    # 2. Balance-sheet debt (max across tags so `LongTermDebtNoncurrent=0` never shadows `SeniorNotes`)
    lt_debt = extract_pit_instant_max(gaap, DEBT_LONG_GAAP_TAGS, period_end, ref_date) or 0.0
    st_debt = extract_pit_instant_max(gaap, DEBT_SHORT_GAAP_TAGS, period_end, ref_date) or 0.0
    conv_debt = extract_pit_instant_max(gaap, CONVERTIBLE_DEBT_TAGS, period_end, ref_date) or 0.0
    total_debt = round(max(lt_debt + st_debt, conv_debt), 2)
    cash_usd = round(max(0.0, extract_pit_instant_max(gaap, CASH_GAAP_TAGS, period_end, ref_date) or 0.0), 2)

    # 3. Split-invariant Market Cap via EntityPublicFloat(t_fl) * (P_adj(t_ref) / P_adj(t_fl))
    shares_rec = _latest_pit_fact(dei, DEI_SHARE_TAGS, "shares", ref_date, max_age_days, 100_000.0) or _latest_pit_fact(
        gaap, GAAP_SHARE_TAGS, "shares", ref_date, max_age_days, 100_000.0
    )
    float_rec = _latest_pit_fact(dei, DEI_PUBLIC_FLOAT_TAGS, "usd", ref_date, 450, 1_000_000.0)

    px_ref = _clean_pos_float(price_adj_ref)
    mcap_sh = (shares_rec[0] * px_ref) if (shares_rec is not None and px_ref is not None) else None
    mcap_fl: Optional[float] = None
    if float_rec is not None and px_ref is not None and callable(close_lookup_fn):
        fl_usd, fl_end, _ = float_rec
        px_fl = None
        ceil_dt = min(fl_end, ref_date)
        for back in range(8):
            px_fl = _clean_pos_float(close_lookup_fn((ceil_dt - timedelta(days=back)).isoformat()))
            if px_fl is not None:
                break
        if px_fl is not None:
            mcap_fl = fl_usd * (px_ref / px_fl)

    mcap_usd: Optional[float] = None
    mcap_source = "UNAVAILABLE"
    split_corrected = False
    if mcap_sh is not None and mcap_fl is not None and mcap_sh > 0.0:
        ratio = mcap_fl / mcap_sh
        if 0.55 <= ratio <= 1.25:
            mcap_usd = mcap_sh if ratio <= 1.0 else mcap_fl
            mcap_source = "XBRL_SHARES_AND_FLOAT_VERIFIED"
        else:
            mcap_usd = mcap_fl
            mcap_source = "XBRL_PUBLIC_FLOAT_SPLIT_SAFE"
            split_corrected = True
    elif mcap_fl is not None:
        mcap_usd, mcap_source = mcap_fl, "XBRL_PUBLIC_FLOAT_ONLY"
    elif mcap_sh is not None:
        mcap_usd, mcap_source = mcap_sh, "XBRL_SHARES_ONLY"

    return {
        "ref_date": ref_date.isoformat(),
        "period_end": period_end.isoformat(),
        "quarterly_ocf_usd": q_ocf,
        "ocf_was_decumulated": was_decumulated,
        "total_debt_usd": total_debt,
        "convertible_debt_usd": round(conv_debt, 2),
        "cash_usd": cash_usd,
        "market_cap_usd": round(mcap_usd, 2) if mcap_usd is not None else None,
        "market_cap_source": mcap_source,
        "split_distortion_corrected": split_corrected,
    }
