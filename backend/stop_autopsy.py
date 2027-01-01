from __future__ import annotations

import csv
import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_CLOUD_JSON_PATH = DATA_DIR / "cloud_signal_journal.json"
DEFAULT_LOCAL_DB_PATH = DATA_DIR / "trades.db"
DEFAULT_LOCAL_CSV_PATH = DATA_DIR / "ai_signal_journal.csv"
DEFAULT_REPORT_MD_PATH = DATA_DIR / "stop_autopsy_report.md"
DEFAULT_REPORT_JSON_PATH = DATA_DIR / "stop_autopsy_report.json"

IST_TZ = timezone(timedelta(hours=3))

POST_HOC_TAGS = {"FAST_WHIPSAW"}

TAG_ORDER = (
    "ASIA_LOW_LIQ",
    "EXCESSIVE_DISPLACEMENT",
    "FAST_WHIPSAW",
    "TIGHT_SL",
    "WIDE_SL",
    "COUNTER_TREND_OR_REGIME_TRAP",
    "NEWS_VOLATILITY",
)


def _parse_dt(raw: Any) -> datetime | None:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _to_bool(val: Any) -> bool | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    text = str(val).strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    return None


def _normalize_signal(raw: dict[str, Any], origin: str) -> dict[str, Any]:
    created_dt = _parse_dt(raw.get("created_at"))
    resolved_dt = _parse_dt(raw.get("resolved_at"))
    entry = _to_float(raw.get("entry"))
    sl = _to_float(raw.get("sl"))
    tp = _to_float(raw.get("tp"))
    close_price = _to_float(raw.get("close_price"))
    pnl_r = _to_float(raw.get("pnl_r"))
    pnl_usd = _to_float(raw.get("pnl_usd"))
    dur = _to_float(raw.get("duration_minutes"))
    if dur is None and created_dt and resolved_dt:
        dur = max(0.0, (resolved_dt - created_dt).total_seconds() / 60.0)
    status = str(raw.get("status") or "").strip().upper()
    if pnl_r is None:
        if status == "TP_HIT":
            pnl_r = 2.0
        elif status == "SL_HIT":
            pnl_r = -1.0
        else:
            pnl_r = 0.0

    news_ctx = raw.get("news_context")
    if news_ctx is not None:
        news_ctx = str(news_ctx).strip() or None

    raw_skill_tags = raw.get("skill_tags")
    skill_tags: dict[str, Any] | None = None
    if isinstance(raw_skill_tags, dict):
        skill_tags = raw_skill_tags
    elif isinstance(raw_skill_tags, str) and raw_skill_tags.strip():
        try:
            parsed = json.loads(raw_skill_tags)
            if isinstance(parsed, dict):
                skill_tags = parsed
        except Exception:
            skill_tags = None

    return {
        "origin": origin,
        "id": raw.get("id"),
        "source": str(raw.get("source") or origin),
        "created_at": created_dt.isoformat() if created_dt else str(raw.get("created_at") or ""),
        "resolved_at": resolved_dt.isoformat() if resolved_dt else None,
        "symbol": str(raw.get("symbol") or "XAUUSD"),
        "direction": str(raw.get("direction") or "").strip().upper(),
        "entry": entry,
        "sl": sl,
        "tp": tp,
        "close_price": close_price,
        "sl_distance": round(abs(entry - sl), 4) if (entry is not None and sl is not None) else None,
        "status": status,
        "pnl_r": round(pnl_r, 4),
        "pnl_usd": round(pnl_usd, 2) if pnl_usd is not None else 0.0,
        "duration_minutes": int(dur) if dur is not None else None,
        "trigger_label": str(raw.get("trigger_label") or ""),
        "sweep_type": str(raw.get("sweep_type")).strip() if raw.get("sweep_type") else None,
        "displacement_ratio": _to_float(raw.get("displacement_ratio")),
        "mss_confirmed": _to_bool(raw.get("mss_confirmed")),
        "news_context": news_ctx,
        "session": str(raw.get("session") or ""),
        "skill_tags": skill_tags,
    }


def load_cloud_signals(cloud_json_path: Path | None = None) -> list[dict[str, Any]]:
    path = cloud_json_path or DEFAULT_CLOUD_JSON_PATH
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [_normalize_signal(row, origin="cloud") for row in data if isinstance(row, dict)]


def load_local_db_signals(db_path: Path | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (ai_signals, shadow_signals) from SQLite if present."""
    path = db_path or DEFAULT_LOCAL_DB_PATH
    if not path.exists():
        return [], []
    ai_rows: list[dict[str, Any]] = []
    shadow_rows: list[dict[str, Any]] = []
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "ai_signals" in tables:
            for r in conn.execute("SELECT * FROM ai_signals ORDER BY created_at ASC, id ASC").fetchall():
                d = dict(r)
                d.setdefault("source", "MT5")
                ai_rows.append(_normalize_signal(d, origin="local_db"))
        if "shadow_signals" in tables:
            for r in conn.execute("SELECT * FROM shadow_signals ORDER BY timestamp_utc ASC, id ASC").fetchall():
                shadow_rows.append(dict(r))
    finally:
        conn.close()
    return ai_rows, shadow_rows


def load_local_csv_signals(csv_path: Path | None = None) -> list[dict[str, Any]]:
    path = csv_path or DEFAULT_LOCAL_CSV_PATH
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            row.setdefault("source", "MT5")
            out.append(_normalize_signal(row, origin="local_csv"))
    return out


def merge_signals(
    cloud_signals: list[dict[str, Any]],
    local_db_signals: list[dict[str, Any]],
    local_csv_signals: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Merge cloud + local DB + local CSV signals while deduplicating local CSV entries
    that already exist in local DB (matched by created_at minute, direction, entry).
    """
    merged: list[dict[str, Any]] = list(cloud_signals)
    seen_local: set[tuple[str, str, float | None]] = set()

    for s in local_db_signals:
        key = (s["created_at"][:16], s["direction"], round(s["entry"], 2) if s["entry"] is not None else None)
        seen_local.add(key)
        merged.append(s)

    for s in local_csv_signals:
        key = (s["created_at"][:16], s["direction"], round(s["entry"], 2) if s["entry"] is not None else None)
        if key in seen_local:
            continue
        seen_local.add(key)
        merged.append(s)

    return merged


def classify_trade_tags(trade: dict[str, Any]) -> list[str]:
    """Classify a signal into all matching root-cause / regime tags."""
    tags: list[str] = []

    # 1. ASIA_LOW_LIQ (02:00 <= IST < 10:00)
    created_dt = _parse_dt(trade.get("created_at"))
    if created_dt is not None:
        ist_dt = created_dt.astimezone(IST_TZ)
        ist_mins = ist_dt.hour * 60 + ist_dt.minute
        if 2 * 60 <= ist_mins < 10 * 60:
            tags.append("ASIA_LOW_LIQ")

    # 2. EXCESSIVE_DISPLACEMENT (displacement_ratio > 2.5)
    disp = _to_float(trade.get("displacement_ratio"))
    if disp is not None and disp > 2.5:
        tags.append("EXCESSIVE_DISPLACEMENT")

    # 3. FAST_WHIPSAW (duration <= 30 min)
    dur = trade.get("duration_minutes")
    if dur is not None and int(dur) <= 30:
        tags.append("FAST_WHIPSAW")

    # 4. TIGHT_SL (< 6.0) / WIDE_SL (> 12.0)
    sl_dist = _to_float(trade.get("sl_distance"))
    if sl_dist is None and trade.get("entry") is not None and trade.get("sl") is not None:
        sl_dist = abs(float(trade["entry"]) - float(trade["sl"]))
    if sl_dist is not None:
        if sl_dist < 6.0:
            tags.append("TIGHT_SL")
        elif sl_dist > 12.0:
            tags.append("WIDE_SL")

    # 5. COUNTER_TREND_OR_REGIME_TRAP (BUY + H1 BULLISH or direction/trend mismatch)
    direction = str(trade.get("direction") or "").upper()
    trig = str(trade.get("trigger_label") or "").upper()
    if direction == "BUY":
        if "H1 BULLISH" in trig or "H1 BEARISH" in trig or "H4 BEARISH" in trig:
            tags.append("COUNTER_TREND_OR_REGIME_TRAP")
    elif direction == "SELL":
        if "H1 BULLISH" in trig or "H4 BULLISH" in trig:
            tags.append("COUNTER_TREND_OR_REGIME_TRAP")

    # 6. NEWS_VOLATILITY (news_context non-empty)
    if str(trade.get("news_context") or "").strip():
        tags.append("NEWS_VOLATILITY")

    return tags


def _summarize_shadow_rows(shadow_rows: list[dict[str, Any]]) -> dict[str, Any]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in shadow_rows:
        buckets[str(r.get("block_reason") or "UNKNOWN")].append(r)

    by_reason = []
    for reason in sorted(buckets.keys()):
        items = buckets[reason]
        tp = sum(1 for x in items if x.get("status") == "SHADOW_TP_HIT")
        sl = sum(1 for x in items if x.get("status") == "SHADOW_SL_HIT")
        pend = sum(1 for x in items if x.get("status") == "SHADOW_PENDING")
        denom = tp + sl
        by_reason.append(
            {
                "block_reason": reason,
                "total": len(items),
                "sl_hit": sl,
                "tp_hit": tp,
                "pending": pend,
                "saved_rate": round((sl / denom) * 100.0, 1) if denom > 0 else 0.0,
            }
        )

    tot_tp = sum(b["tp_hit"] for b in by_reason)
    tot_sl = sum(b["sl_hit"] for b in by_reason)
    tot_pend = sum(b["pending"] for b in by_reason)
    tot_denom = tot_tp + tot_sl
    return {
        "total": len(shadow_rows),
        "sl_hit": tot_sl,
        "tp_hit": tot_tp,
        "pending": tot_pend,
        "saved_rate": round((tot_sl / tot_denom) * 100.0, 1) if tot_denom > 0 else 0.0,
        "by_reason": by_reason,
    }


TP1_OUTCOME_ORDER = (
    "SL_BEFORE_TP1",
    "TP1_THEN_BE",
    "TP1_THEN_TP2",
    "TP1_THEN_EXPIRED",
    "EXPIRED_NO_TP1",
    "INSUFFICIENT_DATA",
)

MTF_LABEL_ORDER = (
    "FULL_ALIGNMENT",
    "PARTIAL_ALIGNMENT",
    "COUNTER_TREND_TRAP",
    "RANGE_OR_CHOP",
    "INSUFFICIENT_DATA",
)


def _bucket_perf(items: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(1 for x in items if x["status"] == "TP_HIT")
    sl = sum(1 for x in items if x["status"] == "SL_HIT")
    expired = sum(1 for x in items if x["status"] == "EXPIRED")
    denom = tp + sl
    return {
        "total": len(items),
        "tp_hit": tp,
        "sl_hit": sl,
        "expired": expired,
        "win_rate": round((tp / denom) * 100.0, 1) if denom > 0 else 0.0,
        "net_r": round(sum(float(x.get("pnl_r") or 0.0) for x in items), 2),
    }


def _summarize_skill_tags(signals: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Summarize read-only shadow `skill_tags` across resolved (TP_HIT, SL_HIT, EXPIRED) signals.
    Legacy records without `skill_tags` are counted as `untagged_total` and safely skipped.
    """
    eligible = [s for s in signals if s.get("status") in ("TP_HIT", "SL_HIT", "EXPIRED")]
    tagged = [s for s in eligible if isinstance(s.get("skill_tags"), dict) and s["skill_tags"]]
    untagged_total = len(eligible) - len(tagged)

    # 1. order_block_mitigation
    ob_all: list[dict[str, Any]] = []
    ob_passed_true: list[dict[str, Any]] = []
    ob_passed_false: list[dict[str, Any]] = []
    ob_not_found: list[dict[str, Any]] = []
    for s in tagged:
        ob = s["skill_tags"].get("order_block_mitigation")
        if not isinstance(ob, dict):
            continue
        ob_all.append(s)
        if ob.get("ob_passed") is True:
            ob_passed_true.append(s)
        else:
            ob_passed_false.append(s)
        if ob.get("ob_found") is False:
            ob_not_found.append(s)

    ob_true_perf = _bucket_perf(ob_passed_true)
    ob_false_perf = _bucket_perf(ob_passed_false)
    ob_not_found_perf = _bucket_perf(ob_not_found)
    ob_all_net_r = round(sum(float(x.get("pnl_r") or 0.0) for x in ob_all), 2)
    ob_only_passed_delta_r = round(ob_true_perf["net_r"] - ob_all_net_r, 2)

    # 2. tp1_breakeven
    tp1_outcome_counts: dict[str, int] = {k: 0 for k in TP1_OUTCOME_ORDER}
    tp1_simulated = 0
    tp1_planned_only = 0
    tp1_classic_r = 0.0
    tp1_shadow_r = 0.0
    for s in tagged:
        tp1 = s["skill_tags"].get("tp1_breakeven")
        if not isinstance(tp1, dict):
            continue
        outcome_tag = tp1.get("outcome_tag")
        if outcome_tag:
            tag_str = str(outcome_tag)
            tp1_outcome_counts[tag_str] = tp1_outcome_counts.get(tag_str, 0) + 1
            tp1_simulated += 1
            c_r = _to_float(tp1.get("classic_r"))
            if c_r is None:
                c_r = float(s.get("pnl_r") or 0.0)
            s_r = _to_float(tp1.get("shadow_r"))
            if s_r is None:
                s_r = 0.0
            tp1_classic_r += c_r
            tp1_shadow_r += s_r
        elif tp1.get("tp1_price") is not None or tp1.get("be_sl_price") is not None:
            tp1_planned_only += 1

    tp1_classic_r = round(tp1_classic_r, 2)
    tp1_shadow_r = round(tp1_shadow_r, 2)
    tp1_delta_r = round(tp1_shadow_r - tp1_classic_r, 2)

    # 3. mtf_regime_alignment
    mtf_by_label_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    mtf_passed_true: list[dict[str, Any]] = []
    mtf_passed_false: list[dict[str, Any]] = []
    for s in tagged:
        mtf = s["skill_tags"].get("mtf_regime_alignment")
        if not isinstance(mtf, dict):
            continue
        lbl = str(mtf.get("regime_label") or "INSUFFICIENT_DATA")
        mtf_by_label_buckets[lbl].append(s)
        if mtf.get("regime_passed") is True:
            mtf_passed_true.append(s)
        else:
            mtf_passed_false.append(s)

    seen_labels = list(MTF_LABEL_ORDER)
    for lbl in sorted(mtf_by_label_buckets.keys()):
        if lbl not in seen_labels:
            seen_labels.append(lbl)
    mtf_by_label = [
        {"regime_label": lbl, **_bucket_perf(mtf_by_label_buckets.get(lbl, []))}
        for lbl in seen_labels
    ]

    return {
        "tagged_total": len(tagged),
        "untagged_total": untagged_total,
        "order_block_mitigation": {
            "total": len(ob_all),
            "ob_passed_true": ob_true_perf,
            "ob_passed_false": ob_false_perf,
            "ob_not_found": ob_not_found_perf,
            "all_net_r": ob_all_net_r,
            "only_passed_delta_r": ob_only_passed_delta_r,
        },
        "tp1_breakeven": {
            "simulated_count": tp1_simulated,
            "planned_only_count": tp1_planned_only,
            "outcome_counts": tp1_outcome_counts,
            "total_classic_r": tp1_classic_r,
            "total_shadow_r": tp1_shadow_r,
            "delta_r": tp1_delta_r,
        },
        "mtf_regime_alignment": {
            "total": len(mtf_passed_true) + len(mtf_passed_false),
            "by_label": mtf_by_label,
            "passed_true": _bucket_perf(mtf_passed_true),
            "passed_false": _bucket_perf(mtf_passed_false),
        },
    }


def _compute_group_metrics(items: list[dict[str, Any]], total_sl: int, baseline_net_r: float) -> dict[str, Any]:
    sl_count = sum(1 for x in items if x["status"] == "SL_HIT")
    tp_count = sum(1 for x in items if x["status"] == "TP_HIT")
    total = sl_count + tp_count
    win_rate = round((tp_count / total) * 100.0, 1) if total > 0 else 0.0
    net_r = round(sum(float(x.get("pnl_r") or 0.0) for x in items), 2)
    counterfactual_net_r = round(baseline_net_r - net_r, 2)
    counterfactual_delta_r = round(-net_r, 2)
    return {
        "count": sl_count,
        "sl_share_pct": round((sl_count / total_sl) * 100.0, 1) if total_sl > 0 else 0.0,
        "tp_count": tp_count,
        "total": total,
        "win_rate": win_rate,
        "net_r": net_r,
        "counterfactual_net_r": counterfactual_net_r,
        "counterfactual_delta_r": counterfactual_delta_r,
    }


def run_stop_autopsy(
    cloud_json_path: Path | None = None,
    db_path: Path | None = None,
    csv_path: Path | None = None,
) -> dict[str, Any]:
    """Run full Stop Autopsy across cloud JSON, local SQLite (ai_signals + shadow_signals), and local CSV."""
    cloud_sigs = load_cloud_signals(cloud_json_path)
    db_ai_sigs, shadow_rows = load_local_db_signals(db_path)
    csv_sigs = load_local_csv_signals(csv_path)

    all_signals = merge_signals(cloud_sigs, db_ai_sigs, csv_sigs)
    closed = [s for s in all_signals if s["status"] in ("TP_HIT", "SL_HIT")]

    total_tp = sum(1 for s in closed if s["status"] == "TP_HIT")
    total_sl = sum(1 for s in closed if s["status"] == "SL_HIT")
    baseline_net_r = round(sum(float(s.get("pnl_r") or 0.0) for s in closed), 2)
    baseline_net_usd = round(sum(float(s.get("pnl_usd") or 0.0) for s in closed), 2)
    baseline_wr = round((total_tp / len(closed)) * 100.0, 1) if closed else 0.0

    tag_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    tagged_closed: list[tuple[dict[str, Any], list[str]]] = []

    for s in closed:
        tags = classify_trade_tags(s)
        tagged_closed.append((s, tags))
        for t in tags:
            tag_buckets[t].append(s)

    by_tag: list[dict[str, Any]] = []
    for tag in TAG_ORDER:
        items = tag_buckets.get(tag, [])
        metrics = _compute_group_metrics(items, total_sl=total_sl, baseline_net_r=baseline_net_r)
        by_tag.append(
            {
                "tag": tag,
                "filterable": tag not in POST_HOC_TAGS,
                **metrics,
            }
        )
    by_tag.sort(key=lambda r: (r["net_r"], -r["count"]))

    # Compute Top 3 losing combinations across pre-entry filterable features (tag pairs + direction+tag pairs)
    combo_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s, tags in tagged_closed:
        filterable_tags = sorted(t for t in tags if t not in POST_HOC_TAGS)
        for a, b in combinations(filterable_tags, 2):
            combo_buckets[f"{a} + {b}"].append(s)
        if s.get("direction") in ("BUY", "SELL"):
            for t in filterable_tags:
                if t == "COUNTER_TREND_OR_REGIME_TRAP":
                    continue
                combo_buckets[f"{t} + {s['direction']}"].append(s)

    combo_rows: list[dict[str, Any]] = []
    for label, items in combo_buckets.items():
        if len(items) < 2:
            continue
        metrics = _compute_group_metrics(items, total_sl=total_sl, baseline_net_r=baseline_net_r)
        if metrics["net_r"] < 0:
            combo_rows.append({"combination": label, **metrics})
    combo_rows.sort(key=lambda r: (r["net_r"], r["win_rate"], -r["count"]))
    top_3_combinations = combo_rows[:3]

    # Origin breakdown (cloud vs local)
    origin_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in closed:
        origin_buckets["cloud" if s["origin"] == "cloud" else "local"].append(s)
    by_origin = {}
    for orig in ("cloud", "local"):
        items = origin_buckets.get(orig, [])
        tp = sum(1 for x in items if x["status"] == "TP_HIT")
        sl = sum(1 for x in items if x["status"] == "SL_HIT")
        tot = tp + sl
        by_origin[orig] = {
            "total": tot,
            "tp_hit": tp,
            "sl_hit": sl,
            "win_rate": round((tp / tot) * 100.0, 1) if tot > 0 else 0.0,
            "net_r": round(sum(float(x.get("pnl_r") or 0.0) for x in items), 2),
        }

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "sources": {
            "cloud_total": len(cloud_sigs),
            "local_db_total": len(db_ai_sigs),
            "local_csv_total": len(csv_sigs),
            "merged_total": len(all_signals),
            "shadow_total": len(shadow_rows),
        },
        "baseline": {
            "closed_total": len(closed),
            "tp_hit": total_tp,
            "sl_hit": total_sl,
            "win_rate": baseline_wr,
            "net_r": baseline_net_r,
            "net_usd": baseline_net_usd,
            "by_origin": by_origin,
        },
        "by_tag": by_tag,
        "top_3_combinations": top_3_combinations,
        "shadow_summary": _summarize_shadow_rows(shadow_rows),
        "skill_summary": _summarize_skill_tags(all_signals),
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    base = report["baseline"]
    lines = [
        "# FeedRader Stop Otopsisi Raporu",
        "",
        f"- **Oluşturulma (UTC):** `{report['generated_at_utc']}`",
        f"- **Kapanmış Toplam (`TP+SL`):** **{base['closed_total']}** (`{base['tp_hit']} TP_HIT` / `{base['sl_hit']} SL_HIT` · **%{base['win_rate']:.1f} Win Rate** · **{base['net_r']:+.1f}R** / **${base['net_usd']:+,.2f}**)",
        f"- **Cloud:** `{base['by_origin']['cloud']['tp_hit']} TP / {base['by_origin']['cloud']['sl_hit']} SL` (**%{base['by_origin']['cloud']['win_rate']:.1f}**, `{base['by_origin']['cloud']['net_r']:+.1f}R`) | **Yerel:** `{base['by_origin']['local']['tp_hit']} TP / {base['by_origin']['local']['sl_hit']} SL` (**%{base['by_origin']['local']['win_rate']:.1f}**, `{base['by_origin']['local']['net_r']:+.1f}R`)",
        "",
        "## 1. Neden Etiketi Kırılımı ve Counterfactual Simülasyon",
        "",
        "| Neden Etiketi | `SL_HIT` | SL Payı (%) | `TP_HIT` | Win Rate | Grup Net `R` | Filtrelenseydi Net `R` | Delta `R` |",
        "| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for row in report["by_tag"]:
        note = " *(tanısal)*" if not row["filterable"] else ""
        lines.append(
            f"| `{row['tag']}`{note} | {row['count']} | %{row['sl_share_pct']:.1f} | {row['tp_count']} | "
            f"%{row['win_rate']:.1f} | {row['net_r']:+.1f}R | {row['counterfactual_net_r']:+.1f}R | {row['counterfactual_delta_r']:+.1f}R |"
        )

    lines.extend([
        "",
        "## 2. En Çok Kaybettiren Top 3 Kombinasyon (Filtrelenebilir)",
        "",
    ])
    if report["top_3_combinations"]:
        lines.append("| # | Kombinasyon | `SL_HIT` | `TP_HIT` | Win Rate | Grup Net `R` | Filtrelenseydi Net `R` | Delta `R` |")
        lines.append("| :---: | --- | :---: | :---: | :---: | :---: | :---: | :---: |")
        for idx, c in enumerate(report["top_3_combinations"], 1):
            lines.append(
                f"| {idx} | `{c['combination']}` | {c['count']} | {c['tp_count']} | %{c['win_rate']:.1f} | "
                f"{c['net_r']:+.1f}R | {c['counterfactual_net_r']:+.1f}R | {c['counterfactual_delta_r']:+.1f}R |"
            )
    else:
        lines.append("- Yeterli negatif kombinasyon bulunamadı.")

    sh = report["shadow_summary"]
    lines.extend([
        "",
        "## 3. Gölge Takip (`shadow_signals`) Özeti",
        "",
        f"- **Toplam Engellenen Aday:** `{sh['total']}` (`{sh['sl_hit']} SHADOW_SL_HIT` kurtarılan / `{sh['tp_hit']} SHADOW_TP_HIT` kaçan / `{sh['pending']} SHADOW_PENDING` · **%{sh['saved_rate']:.1f} saved_rate**)",
        "",
    ])
    if sh["by_reason"]:
        lines.append("| `block_reason` | Toplam | `SHADOW_SL_HIT` | `SHADOW_TP_HIT` | `SHADOW_PENDING` | `saved_rate` |")
        lines.append("| --- | :---: | :---: | :---: | :---: | :---: |")
        for b in sh["by_reason"]:
            lines.append(
                f"| `{b['block_reason']}` | {b['total']} | {b['sl_hit']} | {b['tp_hit']} | {b['pending']} | %{b['saved_rate']:.1f} |"
            )

    sk = report.get("skill_summary") or {}
    lines.extend([
        "",
        "## Gölge Skill Performans Özeti",
        "",
    ])
    if not sk or sk.get("tagged_total", 0) == 0:
        lines.append("- Henüz gölge skill verisi birikmedi.")
    else:
        lines.append(
            f"- **Etiketli Kayıt:** `{sk['tagged_total']}` | **Etiketsiz (eski):** `{sk['untagged_total']}`"
        )
        ob = sk["order_block_mitigation"]
        lines.extend([
            "",
            "### 1. Order Block + Mean Threshold (`order_block_mitigation`)",
            "",
            "| Grup | Toplam | `TP_HIT` | `SL_HIT` | `EXPIRED` | Win Rate | Net `R` |",
            "| --- | :---: | :---: | :---: | :---: | :---: | :---: |",
            f"| `ob_passed == True` | {ob['ob_passed_true']['total']} | {ob['ob_passed_true']['tp_hit']} | {ob['ob_passed_true']['sl_hit']} | {ob['ob_passed_true']['expired']} | %{ob['ob_passed_true']['win_rate']:.1f} | {ob['ob_passed_true']['net_r']:+.2f}R |",
            f"| `ob_passed == False` | {ob['ob_passed_false']['total']} | {ob['ob_passed_false']['tp_hit']} | {ob['ob_passed_false']['sl_hit']} | {ob['ob_passed_false']['expired']} | %{ob['ob_passed_false']['win_rate']:.1f} | {ob['ob_passed_false']['net_r']:+.2f}R |",
            f"| `ob_found == False` | {ob['ob_not_found']['total']} | {ob['ob_not_found']['tp_hit']} | {ob['ob_not_found']['sl_hit']} | {ob['ob_not_found']['expired']} | %{ob['ob_not_found']['win_rate']:.1f} | {ob['ob_not_found']['net_r']:+.2f}R |",
            "",
            f"- Sadece `ob_passed == True` açılsaydı **Delta R:** **`{ob['only_passed_delta_r']:+.2f}R`** (Tüm OB etiketli Net R: `{ob['all_net_r']:+.2f}R`)",
        ])

        tp1 = sk["tp1_breakeven"]
        lines.extend([
            "",
            "### 2. TP1 + Breakeven (`tp1_breakeven`)",
            "",
            f"- **Simüle edilen:** `{tp1['simulated_count']}` | **Sadece planlı (`planned_only_count`):** `{tp1['planned_only_count']}` | **Classic R:** `{tp1['total_classic_r']:+.2f}R` | **Shadow R:** `{tp1['total_shadow_r']:+.2f}R` | **Delta R:** **`{tp1['delta_r']:+.2f}R`**",
            "",
            "| `outcome_tag` | Adet |",
            "| --- | :---: |",
        ])
        for tag_name, cnt in tp1["outcome_counts"].items():
            lines.append(f"| `{tag_name}` | {cnt} |")

        mtf = sk["mtf_regime_alignment"]
        lines.extend([
            "",
            "### 3. MTF Rejim Uyum (`mtf_regime_alignment`)",
            "",
            "| Grup / `regime_label` | Toplam | `TP_HIT` | `SL_HIT` | `EXPIRED` | Win Rate | Net `R` |",
            "| --- | :---: | :---: | :---: | :---: | :---: | :---: |",
        ])
        for row in mtf["by_label"]:
            lines.append(
                f"| `{row['regime_label']}` | {row['total']} | {row['tp_hit']} | {row['sl_hit']} | {row['expired']} | %{row['win_rate']:.1f} | {row['net_r']:+.2f}R |"
            )
        lines.append(
            f"| **`regime_passed == True`** | {mtf['passed_true']['total']} | {mtf['passed_true']['tp_hit']} | {mtf['passed_true']['sl_hit']} | {mtf['passed_true']['expired']} | %{mtf['passed_true']['win_rate']:.1f} | {mtf['passed_true']['net_r']:+.2f}R |"
        )
        lines.append(
            f"| **`regime_passed == False`** | {mtf['passed_false']['total']} | {mtf['passed_false']['tp_hit']} | {mtf['passed_false']['sl_hit']} | {mtf['passed_false']['expired']} | %{mtf['passed_false']['win_rate']:.1f} | {mtf['passed_false']['net_r']:+.2f}R |"
        )

    return "\n".join(lines) + "\n"


def write_reports(
    report: dict[str, Any],
    md_path: Path | None = None,
    json_path: Path | None = None,
) -> tuple[Path, Path]:
    md_target = md_path or DEFAULT_REPORT_MD_PATH
    json_target = json_path or DEFAULT_REPORT_JSON_PATH
    md_target.parent.mkdir(parents=True, exist_ok=True)
    json_target.parent.mkdir(parents=True, exist_ok=True)
    json_target.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    md_target.write_text(render_markdown_report(report), encoding="utf-8")
    return md_target, json_target
