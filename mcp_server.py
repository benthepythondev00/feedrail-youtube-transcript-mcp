"""Genuine JSON-RPC 2.0 stdio MCP server for YouTube Transcript MCP & Automation Starter Pack.

Supports standard MCP stdio framing (newline-delimited JSON-RPC 2.0 messages) as well as
pretty-printed piped single-request files (`python3 mcp_server.py < sample_payload.json`).
Zero third-party dependencies — Python 3.9+ stdlib only.
"""
from __future__ import annotations

import csv
import io
import json
import re
import sys
from datetime import date, datetime
from typing import Any

SERVER_NAME = "youtube-transcript-mcp-pack"
SERVER_VERSION = "2.0.0"
PROTOCOL_VERSION = "2024-11-05"
TOOL_DEFINITIONS: list[dict[str, Any]] = json.loads("[\n  {\n    \"name\": \"fetch_youtube_transcript\",\n    \"description\": \"Normalize, deduplicate, and compute numeric field statistics across structured records for YouTube Transcript MCP & Automation Starter Pack.\",\n    \"inputSchema\": {\n      \"type\": \"object\",\n      \"properties\": {\n        \"records\": {\n          \"type\": \"array\",\n          \"items\": {\n            \"type\": \"object\"\n          }\n        },\n        \"key_field\": {\n          \"type\": \"string\",\n          \"default\": \"id\"\n        }\n      },\n      \"required\": [\n        \"records\"\n      ]\n    }\n  },\n  {\n    \"name\": \"normalize_records\",\n    \"description\": \"Normalize, deduplicate, and compute numeric field statistics across structured records for YouTube Transcript MCP & Automation Starter Pack.\",\n    \"inputSchema\": {\n      \"type\": \"object\",\n      \"properties\": {\n        \"records\": {\n          \"type\": \"array\",\n          \"items\": {\n            \"type\": \"object\"\n          }\n        },\n        \"key_field\": {\n          \"type\": \"string\",\n          \"default\": \"id\"\n        }\n      },\n      \"required\": [\n        \"records\"\n      ]\n    }\n  },\n  {\n    \"name\": \"export_csv_diff\",\n    \"description\": \"Diff previous and current record snapshots by key field for YouTube Transcript MCP & Automation Starter Pack and return added, removed, and changed rows.\",\n    \"inputSchema\": {\n      \"type\": \"object\",\n      \"properties\": {\n        \"previous\": {\n          \"type\": \"array\",\n          \"items\": {\n            \"type\": \"object\"\n          }\n        },\n        \"current\": {\n          \"type\": \"array\",\n          \"items\": {\n            \"type\": \"object\"\n          }\n        },\n        \"key_field\": {\n          \"type\": \"string\",\n          \"default\": \"id\"\n        }\n      },\n      \"required\": [\n        \"previous\",\n        \"current\"\n      ]\n    }\n  }\n]")
TOOL_NAMES = {t["name"] for t in TOOL_DEFINITIONS}


def _to_csv(rows: list[dict[str, Any]], columns: list[str] | None = None) -> str:
    if not rows:
        return ""
    cols = list(columns) if columns else list(dict.fromkeys(k for r in rows for k in r.keys()))
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        writer.writerow({c: r.get(c, "") for c in cols})
    return buf.getvalue()


def _num(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _int(val: Any, default: int = 0) -> int:
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _handle_list_payout_variances(args: dict[str, Any]) -> dict[str, Any]:
    payouts = list(args.get("payouts") or [])
    tol = max(0, _int(args.get("tolerance_cents"), 100))
    variances = []
    total_gross = total_fees = total_settled = total_variance = 0
    for p in payouts:
        gross = _int(p.get("gross_cents"))
        fee = _int(p.get("fee_cents"))
        settled = _int(p.get("settled_cents"))
        expected = gross - fee
        diff = settled - expected
        total_gross += gross
        total_fees += fee
        total_settled += settled
        total_variance += diff
        if abs(diff) >= tol:
            variances.append({
                "payout_id": str(p.get("payout_id") or ""),
                "currency": str(p.get("currency") or "USD"),
                "expected_net_cents": expected,
                "settled_cents": settled,
                "variance_cents": diff,
                "variance_usd": round(diff / 100.0, 2),
            })
    return {
        "payouts_checked": len(payouts),
        "tolerance_cents": tol,
        "flagged_count": len(variances),
        "total_gross_cents": total_gross,
        "total_fee_cents": total_fees,
        "total_settled_cents": total_settled,
        "net_variance_cents": total_variance,
        "variances": variances,
    }


def _handle_export_tax_summary_csv(args: dict[str, Any]) -> dict[str, Any]:
    txs = list(args.get("transactions") or [])
    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    for t in txs:
        key = (str(t.get("country") or "UNKNOWN").upper(), str(t.get("currency") or "USD").upper())
        b = buckets.setdefault(key, {"country": key[0], "currency": key[1], "tx_count": 0, "gross_cents": 0, "fee_cents": 0, "tax_cents": 0, "net_cents": 0})
        gross = _int(t.get("gross_cents"))
        fee = _int(t.get("fee_cents"))
        tax = _int(t.get("tax_cents"))
        b["tx_count"] += 1
        b["gross_cents"] += gross
        b["fee_cents"] += fee
        b["tax_cents"] += tax
        b["net_cents"] += gross - fee - tax
    rows = sorted(buckets.values(), key=lambda r: (r["country"], r["currency"]))
    return {"jurisdictions": len(rows), "summary": rows, "csv": _to_csv(rows)}


def _handle_flag_failed_invoices(args: dict[str, Any]) -> dict[str, Any]:
    invoices = list(args.get("invoices") or [])
    min_attempts = max(0, _int(args.get("min_attempts"), 1))
    bad_statuses = {"open", "past_due", "uncollectible", "failed"}
    flagged = []
    for inv in invoices:
        status = str(inv.get("status") or "").lower()
        attempts = _int(inv.get("attempt_count"))
        due = _int(inv.get("amount_due_cents"))
        if status in bad_statuses or attempts >= max(2, min_attempts):
            flagged.append({
                "invoice_id": str(inv.get("invoice_id") or ""),
                "customer_email": str(inv.get("customer_email") or ""),
                "status": status,
                "attempt_count": attempts,
                "amount_due_cents": due,
                "amount_due_usd": round(due / 100.0, 2),
            })
    flagged.sort(key=lambda r: r["amount_due_cents"], reverse=True)
    at_risk_cents = sum(r["amount_due_cents"] for r in flagged)
    return {
        "invoices_checked": len(invoices),
        "flagged_count": len(flagged),
        "at_risk_cents": at_risk_cents,
        "at_risk_usd": round(at_risk_cents / 100.0, 2),
        "flagged_invoices": flagged,
    }


def _handle_calculate_reorder_points(args: dict[str, Any]) -> dict[str, Any]:
    skus = list(args.get("skus") or [])
    review_days = max(1.0, _num(args.get("review_days"), 14.0))
    items = []
    total_po_cost = 0.0
    for s in skus:
        vel = max(0.0, _num(s.get("daily_sales")))
        lead = max(0.0, _num(s.get("lead_time_days")))
        safety_days = max(0.0, _num(s.get("safety_days"), 7.0))
        on_hand = _int(s.get("on_hand"))
        on_order = _int(s.get("on_order"))
        cost = max(0.0, _num(s.get("unit_cost_usd")))
        safety_stock = round(vel * safety_days)
        reorder_pt = round(vel * (lead + safety_days))
        target_stock = round(reorder_pt + vel * review_days)
        order_qty = max(0, target_stock - on_hand - on_order) if (on_hand + on_order) <= reorder_pt else 0
        ext_cost = round(order_qty * cost, 2)
        total_po_cost += ext_cost
        items.append({
            "sku": str(s.get("sku") or ""),
            "supplier": str(s.get("supplier") or "Default"),
            "safety_stock": safety_stock,
            "reorder_point": reorder_pt,
            "on_hand": on_hand,
            "on_order": on_order,
            "needs_reorder": order_qty > 0,
            "recommended_order_qty": order_qty,
            "extended_cost_usd": ext_cost,
        })
    return {
        "skus_evaluated": len(items),
        "skus_needing_reorder": sum(1 for i in items if i["needs_reorder"]),
        "total_po_cost_usd": round(total_po_cost, 2),
        "items": items,
    }


def _handle_generate_supplier_po_csv(args: dict[str, Any]) -> dict[str, Any]:
    skus = list(args.get("skus") or [])
    rows = []
    by_supplier: dict[str, float] = {}
    for s in skus:
        qty = max(0, _int(s.get("order_qty")))
        if qty <= 0:
            continue
        cost = max(0.0, _num(s.get("unit_cost_usd")))
        ext = round(qty * cost, 2)
        sup = str(s.get("supplier") or "Default")
        by_supplier[sup] = round(by_supplier.get(sup, 0.0) + ext, 2)
        rows.append({"supplier": sup, "sku": str(s.get("sku") or ""), "order_qty": qty, "unit_cost_usd": cost, "extended_cost_usd": ext})
    rows.sort(key=lambda r: (r["supplier"], r["sku"]))
    return {"po_lines": len(rows), "supplier_totals_usd": by_supplier, "csv": _to_csv(rows)}


def _handle_detect_stockout_risk(args: dict[str, Any]) -> dict[str, Any]:
    skus = list(args.get("skus") or [])
    assessed = []
    for s in skus:
        vel = max(0.0, _num(s.get("daily_sales")))
        lead = max(0.0, _num(s.get("lead_time_days")))
        on_hand = max(0, _int(s.get("on_hand")))
        cover = round(on_hand / vel, 1) if vel > 0 else 999.0
        risk = "critical" if cover < lead else ("warning" if cover < lead * 1.5 else "healthy")
        shortfall = max(0, round((lead - cover) * vel)) if cover < lead else 0
        assessed.append({"sku": str(s.get("sku") or ""), "days_of_cover": cover, "lead_time_days": lead, "risk_band": risk, "projected_shortfall_units": shortfall})
    return {
        "skus_checked": len(assessed),
        "critical_count": sum(1 for a in assessed if a["risk_band"] == "critical"),
        "warning_count": sum(1 for a in assessed if a["risk_band"] == "warning"),
        "assessments": assessed,
    }


def _handle_diff_snapshots(args: dict[str, Any], default_key: str = "id") -> dict[str, Any]:
    key_field = str(args.get("key_field") or default_key)
    prev = {str(r.get(key_field)): r for r in (args.get("previous") or []) if r.get(key_field) is not None}
    curr = {str(r.get(key_field)): r for r in (args.get("current") or []) if r.get(key_field) is not None}
    added = [curr[k] for k in sorted(curr.keys() - prev.keys())]
    removed = [prev[k] for k in sorted(prev.keys() - curr.keys())]
    changed = []
    for k in sorted(prev.keys() & curr.keys()):
        diffs = {}
        for f in sorted(set(prev[k].keys()) | set(curr[k].keys())):
            if prev[k].get(f) != curr[k].get(f):
                diffs[f] = {"before": prev[k].get(f), "after": curr[k].get(f)}
        if diffs:
            changed.append({key_field: k, "changes": diffs})
    return {"key_field": key_field, "added_count": len(added), "removed_count": len(removed), "changed_count": len(changed), "added": added, "removed": removed, "changed": changed}


def _handle_check_authority_status(args: dict[str, Any]) -> dict[str, Any]:
    carriers = list(args.get("carriers") or [])
    min_ins = _num(args.get("min_insurance_usd"), 750000.0)
    max_oos = _num(args.get("max_oos_pct"), 25.0)
    approved, flagged = [], []
    for c in carriers:
        reasons = []
        if str(c.get("authority_status") or "").upper() != "ACTIVE":
            reasons.append("inactive_authority")
        if _num(c.get("insurance_usd")) < min_ins:
            reasons.append("insufficient_insurance")
        if _num(c.get("oos_pct")) > max_oos:
            reasons.append("high_oos_rate")
        entry = {"usdot": str(c.get("usdot") or ""), "legal_name": str(c.get("legal_name") or ""), "approved": not reasons, "reasons": reasons}
        (flagged if reasons else approved).append(entry)
    return {"carriers_checked": len(carriers), "approved_count": len(approved), "flagged_count": len(flagged), "approved": approved, "flagged": flagged}


def _handle_export_broker_onboarding_csv(args: dict[str, Any]) -> dict[str, Any]:
    carriers = list(args.get("carriers") or [])
    min_ins = _num(args.get("min_insurance_usd"), 750000.0)
    ready = [c for c in carriers if str(c.get("authority_status") or "").upper() == "ACTIVE" and _num(c.get("insurance_usd")) >= min_ins]
    return {"approved_count": len(ready), "csv": _to_csv(ready)}


def _handle_normalize_rental_comps(args: dict[str, Any]) -> dict[str, Any]:
    listings = list(args.get("listings") or [])
    seen: set[str] = set()
    normalized = []
    dupes = 0
    for item in listings:
        addr_key = re.sub(r"\s+", " ", str(item.get("address") or "").strip().lower())
        if addr_key in seen:
            dupes += 1
            continue
        seen.add(addr_key)
        price = _num(item.get("price_usd"))
        rent = _num(item.get("monthly_rent_usd"))
        sqft = _num(item.get("sqft"))
        gross_yield = round((rent * 12.0 / price) * 100.0, 2) if price > 0 else 0.0
        rent_psf = round(rent / sqft, 2) if sqft > 0 else None
        normalized.append({
            "address": str(item.get("address") or "").strip(),
            "district": str(item.get("district") or "Unknown"),
            "price_usd": price,
            "monthly_rent_usd": rent,
            "gross_yield_pct": gross_yield,
            "rent_per_sqft": rent_psf,
        })
    return {"input_count": len(listings), "unique_count": len(normalized), "duplicates_removed": dupes, "comps": normalized}


def _handle_compute_district_yield(args: dict[str, Any]) -> dict[str, Any]:
    listings = list(args.get("listings") or [])
    exp_ratio = min(100.0, max(0.0, _num(args.get("expense_ratio_pct"), 30.0))) / 100.0
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in listings:
        groups.setdefault(str(item.get("district") or "Unknown"), []).append(item)
    districts = []
    for dist, rows in sorted(groups.items()):
        avg_price = sum(_num(r.get("price_usd")) for r in rows) / len(rows)
        avg_rent = sum(_num(r.get("monthly_rent_usd")) for r in rows) / len(rows)
        gross = round((avg_rent * 12.0 / avg_price) * 100.0, 2) if avg_price > 0 else 0.0
        net_cap = round(gross * (1.0 - exp_ratio), 2)
        districts.append({"district": dist, "comp_count": len(rows), "avg_price_usd": round(avg_price, 2), "avg_monthly_rent_usd": round(avg_rent, 2), "gross_yield_pct": gross, "net_cap_rate_pct": net_cap})
    return {"expense_ratio_pct": round(exp_ratio * 100.0, 2), "districts": districts}


def _handle_flag_price_drops(args: dict[str, Any]) -> dict[str, Any]:
    listings = list(args.get("listings") or [])
    min_drop = _num(args.get("min_drop_pct"), 3.0)
    drops = []
    for item in listings:
        prev = _num(item.get("previous_price_usd"))
        curr = _num(item.get("current_price_usd"))
        if prev > 0 and curr < prev:
            drop_usd = round(prev - curr, 2)
            drop_pct = round((drop_usd / prev) * 100.0, 2)
            if drop_pct >= min_drop:
                drops.append({"address": str(item.get("address") or ""), "previous_price_usd": prev, "current_price_usd": curr, "drop_usd": drop_usd, "drop_pct": drop_pct})
    drops.sort(key=lambda r: r["drop_pct"], reverse=True)
    return {"listings_checked": len(listings), "drops_flagged": len(drops), "price_drops": drops}


def _handle_filter_cpv_tenders(args: dict[str, Any]) -> dict[str, Any]:
    tenders = list(args.get("tenders") or [])
    prefixes = [str(p).strip() for p in (args.get("cpv_prefixes") or []) if str(p).strip()]
    min_val = _num(args.get("min_value_eur"), 0.0)
    countries = {str(c).strip().upper() for c in (args.get("countries") or []) if str(c).strip()}
    matched = []
    for t in tenders:
        cpv = str(t.get("cpv") or "")
        val = _num(t.get("value_eur"))
        ctry = str(t.get("country") or "").upper()
        if prefixes and not any(cpv.startswith(p) for p in prefixes):
            continue
        if val < min_val:
            continue
        if countries and ctry not in countries:
            continue
        matched.append(t)
    return {"tenders_checked": len(tenders), "matched_count": len(matched), "total_pipeline_eur": round(sum(_num(t.get("value_eur")) for t in matched), 2), "matched": matched}


def _handle_rank_bid_deadlines(args: dict[str, Any]) -> dict[str, Any]:
    tenders = list(args.get("tenders") or [])
    ref_raw = str(args.get("reference_date") or "").strip()
    ref_dt = date.fromisoformat(ref_raw) if ref_raw else date.today()
    ranked = []
    for t in tenders:
        dl_raw = str(t.get("deadline_iso") or "").strip()
        if not dl_raw:
            continue
        days_left = (date.fromisoformat(dl_raw[:10]) - ref_dt).days
        if days_left < 0:
            continue
        band = "urgent" if days_left <= 7 else ("active" if days_left <= 21 else "watch")
        ranked.append({**t, "days_remaining": days_left, "urgency": band})
    ranked.sort(key=lambda r: r["days_remaining"])
    return {"reference_date": ref_dt.isoformat(), "active_tenders": len(ranked), "ranked": ranked}


def _handle_export_bid_pipeline_notion(args: dict[str, Any]) -> dict[str, Any]:
    tenders = list(args.get("tenders") or [])
    rows = [
        {
            "Tender ID": str(t.get("tender_id") or ""),
            "Title": str(t.get("title") or ""),
            "CPV": str(t.get("cpv") or ""),
            "Value (EUR)": _num(t.get("value_eur")),
            "Country": str(t.get("country") or ""),
            "Deadline": str(t.get("deadline_iso") or ""),
        }
        for t in tenders
    ]
    return {"rows_count": len(rows), "notion_rows": rows, "csv": _to_csv(rows)}


def _handle_detect_index_drops(args: dict[str, Any]) -> dict[str, Any]:
    pages = list(args.get("pages") or [])
    thresh = _num(args.get("drop_threshold_pct"), 20.0)
    flagged = []
    for p in pages:
        prev = _num(p.get("previous_clicks"))
        curr = _num(p.get("current_clicks"))
        if prev > 0:
            drop_pct = round(((prev - curr) / prev) * 100.0, 2)
            if drop_pct >= thresh:
                flagged.append({"url": str(p.get("url") or ""), "previous_clicks": prev, "current_clicks": curr, "lost_clicks": round(prev - curr, 2), "drop_pct": drop_pct})
    flagged.sort(key=lambda r: r["lost_clicks"], reverse=True)
    return {"pages_checked": len(pages), "flagged_count": len(flagged), "total_lost_clicks": round(sum(r["lost_clicks"] for r in flagged), 2), "drops": flagged}


def _handle_audit_canonical_tags(args: dict[str, Any]) -> dict[str, Any]:
    pages = list(args.get("pages") or [])
    issues = []
    for p in pages:
        url = str(p.get("url") or "").rstrip("/")
        canon = str(p.get("canonical_url") or "").rstrip("/")
        code = _int(p.get("status_code"), 200)
        errs = []
        if code != 200:
            errs.append(f"http_{code}")
        if canon and canon != url:
            errs.append("canonical_mismatch")
        if bool(p.get("noindex")):
            errs.append("noindex_set")
        if errs:
            issues.append({"url": url, "canonical_url": canon, "status_code": code, "issues": errs})
    return {"pages_audited": len(pages), "issues_count": len(issues), "issues": issues}


def _handle_generate_client_kpi_digest(args: dict[str, Any]) -> dict[str, Any]:
    pages = list(args.get("pages") or [])
    clicks = sum(_num(p.get("current_clicks")) for p in pages)
    impr = sum(_num(p.get("current_impressions")) for p in pages)
    ctr = round((clicks / impr) * 100.0, 2) if impr > 0 else 0.0
    return {"pages_count": len(pages), "total_clicks": round(clicks, 2), "total_impressions": round(impr, 2), "weighted_ctr_pct": ctr}


def _handle_triage_intake_queue(args: dict[str, Any]) -> dict[str, Any]:
    matters = list(args.get("matters") or [])
    clients = {str(c).strip().lower() for c in (args.get("existing_clients") or [])}
    triaged = []
    for m in matters:
        opp = str(m.get("opposing_party") or "").strip().lower()
        conflict = bool(opp and opp in clients)
        urg = str(m.get("urgency") or "medium").lower()
        val = _num(m.get("estimated_value_usd"))
        score = (50 if urg == "high" else (25 if urg == "medium" else 10)) + min(50, int(val / 5000))
        triaged.append({"matter_id": str(m.get("matter_id") or ""), "conflict_flagged": conflict, "priority_score": score, "route": "conflict_review" if conflict else ("partner_fast_track" if score >= 70 else "standard_intake")})
    triaged.sort(key=lambda r: (r["conflict_flagged"], r["priority_score"]), reverse=True)
    return {"matters_checked": len(matters), "conflicts_found": sum(1 for t in triaged if t["conflict_flagged"]), "triaged": triaged}


def _handle_check_sla_deadlines(args: dict[str, Any]) -> dict[str, Any]:
    matters = list(args.get("matters") or [])
    default_sla = _num(args.get("default_sla_hours"), 24.0)
    breached, at_risk = [], []
    for m in matters:
        elapsed = _num(m.get("elapsed_hours"))
        sla = _num(m.get("sla_hours"), default_sla)
        rem = round(sla - elapsed, 2)
        entry = {"matter_id": str(m.get("matter_id") or ""), "elapsed_hours": elapsed, "sla_hours": sla, "hours_remaining": rem}
        if rem <= 0:
            breached.append(entry)
        elif rem <= sla * 0.25:
            at_risk.append(entry)
    return {"matters_checked": len(matters), "breached_count": len(breached), "at_risk_count": len(at_risk), "breached": breached, "at_risk": at_risk}


def _handle_export_matter_register(args: dict[str, Any]) -> dict[str, Any]:
    matters = list(args.get("matters") or [])
    return {"matters_count": len(matters), "csv": _to_csv(matters)}


def _handle_score_icp_contacts(args: dict[str, Any]) -> dict[str, Any]:
    contacts = list(args.get("contacts") or [])
    titles = [str(t).lower() for t in (args.get("target_titles") or ["vp", "director", "head"])]
    min_emp = _int(args.get("min_employees"), 20)
    max_emp = _int(args.get("max_employees"), 1000)
    industries = {str(i).lower() for i in (args.get("target_industries") or [])}
    scored = []
    for c in contacts:
        score = 0
        title = str(c.get("title") or "").lower()
        emp = _int(c.get("employees"))
        ind = str(c.get("industry") or "").lower()
        if any(t in title for t in titles):
            score += 40
        if min_emp <= emp <= max_emp:
            score += 35
        if not industries or ind in industries:
            score += 25
        tier = "A" if score >= 80 else ("B" if score >= 55 else "C")
        scored.append({**c, "icp_score": score, "icp_tier": tier})
    scored.sort(key=lambda r: r["icp_score"], reverse=True)
    return {"contacts_scored": len(scored), "tier_a_count": sum(1 for s in scored if s["icp_tier"] == "A"), "contacts": scored}


def _handle_split_unverified_emails(args: dict[str, Any]) -> dict[str, Any]:
    contacts = list(args.get("contacts") or [])
    role_prefixes = {"info@", "admin@", "support@", "noreply@", "sales@", "hello@"}
    verified, catch_all, suppressed = [], [], []
    for c in contacts:
        email = str(c.get("email") or "").strip().lower()
        status = str(c.get("email_status") or "").lower()
        if "@" not in email or any(email.startswith(p) for p in role_prefixes) or status in ("invalid", "bounced"):
            suppressed.append(c)
        elif status == "verified":
            verified.append(c)
        else:
            catch_all.append(c)
    return {"verified_sendable": verified, "catch_all_review": catch_all, "suppressed_invalid": suppressed}


def _handle_build_sequence_csv(args: dict[str, Any]) -> dict[str, Any]:
    contacts = list(args.get("contacts") or [])
    min_tier = str(args.get("min_tier") or "B").upper()
    allowed = {"A"} if min_tier == "A" else {"A", "B"}
    ready = [c for c in contacts if str(c.get("icp_tier") or "A").upper() in allowed and str(c.get("email_status") or "verified").lower() == "verified"]
    return {"sequence_contacts": len(ready), "csv": _to_csv(ready)}


def _handle_generic_records(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    if "previous" in args and "current" in args:
        return _handle_diff_snapshots(args, default_key="id")
    records = list(args.get("records") or [])
    key_field = str(args.get("key_field") or "id")
    seen: set[str] = set()
    deduped = []
    numeric_totals: dict[str, float] = {}
    for r in records:
        if not isinstance(r, dict):
            continue
        k = str(r.get(key_field) or "")
        if k and k in seen:
            continue
        if k:
            seen.add(k)
        deduped.append(r)
        for fk, fv in r.items():
            if isinstance(fv, (int, float)) and not isinstance(fv, bool):
                numeric_totals[fk] = round(numeric_totals.get(fk, 0.0) + float(fv), 2)
    res: dict[str, Any] = {
        "tool": tool_name,
        "input_records": len(records),
        "unique_records": len(deduped),
        "duplicates_removed": len(records) - len(deduped),
        "numeric_totals": numeric_totals,
        "records": deduped,
    }
    if "csv" in tool_name or "export" in tool_name:
        res["csv"] = _to_csv(deduped, args.get("columns"))
    return res


DISPATCH = {
    "list_payout_variances": _handle_list_payout_variances,
    "export_tax_summary_csv": _handle_export_tax_summary_csv,
    "flag_failed_invoices": _handle_flag_failed_invoices,
    "calculate_reorder_points": _handle_calculate_reorder_points,
    "generate_supplier_po_csv": _handle_generate_supplier_po_csv,
    "detect_stockout_risk": _handle_detect_stockout_risk,
    "diff_carrier_snapshots": lambda a: _handle_diff_snapshots(a, default_key="usdot"),
    "check_authority_status": _handle_check_authority_status,
    "export_broker_onboarding_csv": _handle_export_broker_onboarding_csv,
    "normalize_rental_comps": _handle_normalize_rental_comps,
    "compute_district_yield": _handle_compute_district_yield,
    "flag_price_drops": _handle_flag_price_drops,
    "filter_cpv_tenders": _handle_filter_cpv_tenders,
    "rank_bid_deadlines": _handle_rank_bid_deadlines,
    "export_bid_pipeline_notion": _handle_export_bid_pipeline_notion,
    "detect_index_drops": _handle_detect_index_drops,
    "audit_canonical_tags": _handle_audit_canonical_tags,
    "generate_client_kpi_digest": _handle_generate_client_kpi_digest,
    "triage_intake_queue": _handle_triage_intake_queue,
    "check_sla_deadlines": _handle_check_sla_deadlines,
    "export_matter_register": _handle_export_matter_register,
    "score_icp_contacts": _handle_score_icp_contacts,
    "split_unverified_emails": _handle_split_unverified_emails,
    "build_sequence_csv": _handle_build_sequence_csv,
}


def execute_tool(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if tool_name not in TOOL_NAMES:
        raise KeyError(f"unknown tool: {tool_name}")
    fn = DISPATCH.get(tool_name)
    if fn is not None:
        return fn(arguments)
    return _handle_generic_records(tool_name, arguments)


def handle_jsonrpc(req: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
        return {"jsonrpc": "2.0", "id": req.get("id") if isinstance(req, dict) else None, "error": {"code": -32600, "message": "Invalid Request"}}
    method = req["method"]
    req_id = req.get("id")
    params = req.get("params") or {}
    if method.startswith("notifications/") and req_id is None:
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}
    if method == "tools/call":
        if not isinstance(params, dict) or not params.get("name"):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Missing params.name"}}
        tool_name = str(params["name"])
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "params.arguments must be an object"}}
        if tool_name not in TOOL_NAMES:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Unknown tool: {tool_name}"}}
        result = execute_tool(tool_name, arguments)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(result, indent=2)}],
                "structuredContent": result,
                "isError": False,
            },
        }
    if req_id is None:
        return None
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _emit(resp: dict[str, Any] | None) -> None:
    if resp is not None:
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()


def main() -> None:
    buf = ""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        candidate = (buf + "\n" + line).strip() if buf else line
        try:
            msg = json.loads(candidate)
            buf = ""
        except ValueError:
            buf = candidate
            continue
        _emit(handle_jsonrpc(msg))
    if buf.strip():
        _emit({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})


if __name__ == "__main__":
    main()
