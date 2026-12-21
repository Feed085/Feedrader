from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

WEEKDAY_TR = [
    "Pazartesi",
    "Salı",
    "Çarşamba",
    "Perşembe",
    "Cuma",
    "Cumartesi",
    "Pazar",
]


def is_trade_risk_violated(trade: dict[str, Any], risk_limit: float = 60.0) -> bool:
    """Return True if a closed trade exceeded the single-trade loss or risk limit."""
    limit = abs(float(risk_limit))
    if float(trade.get("net_profit", 0.0)) < -limit:
        return True
    risk_amt = trade.get("risk_amount")
    if risk_amt is not None and float(risk_amt) > limit:
        return True
    return False


def _calc_profit_factor(profits: list[float]) -> float | None:
    gross_win = sum(p for p in profits if p > 0)
    gross_loss = abs(sum(p for p in profits if p < 0))
    if gross_loss == 0:
        return None if gross_win == 0 else 999.99
    return round(gross_win / gross_loss, 2)


def compute_bem_status(
    trades: list[dict[str, Any]],
    settings: dict[str, Any],
    reference_dt: datetime | None = None,
) -> dict[str, Any]:
    """Compute live BEM Funding $5K One Challenge evaluation metrics from closed trades only."""
    tz_name = settings.get("timezone", "Europe/Istanbul")
    tz = ZoneInfo(tz_name)
    now_local = (reference_dt or datetime.now(tz)).astimezone(tz)
    today = now_local.date()
    today_str = today.isoformat()

    week_start = today - timedelta(days=today.weekday())
    week_end = week_start + timedelta(days=6)

    starting_balance = float(settings.get("starting_balance", 5000.0))
    profit_target = float(settings.get("profit_target", 450.0))
    rec_min = int(settings.get("recommended_trades_min", 50))
    rec_target = int(settings.get("recommended_trades_target", 100))

    daily_personal = float(settings.get("daily_loss_personal", -70.0))
    daily_bem = float(settings.get("daily_loss_bem", -150.0))
    weekly_limit = float(settings.get("weekly_loss_limit", -150.0))
    dd_personal = float(settings.get("max_trailing_dd_personal", -150.0))
    dd_bem = float(settings.get("max_trailing_dd_bem", -300.0))
    risk_limit = abs(float(settings.get("single_trade_risk_limit", 60.0)))
    consistency_limit_pct = float(settings.get("consistency_limit_pct", 35.0))
    consec_limit = int(settings.get("consecutive_loss_limit", 4))

    ordered = sorted(trades, key=lambda t: (t["close_time"], t["id"]))

    total_net_profit = round(sum(float(t["net_profit"]) for t in ordered), 2)
    current_balance = round(starting_balance + total_net_profit, 2)
    profit_remaining = round(max(0.0, profit_target - total_net_profit), 2)
    profit_progress_pct = round(
        (total_net_profit / profit_target) * 100.0, 2
    ) if profit_target > 0 else 0.0

    # Daily & Weekly closed PnL
    today_trades = [t for t in ordered if t["assigned_date"] == today_str]
    today_pnl = round(sum(float(t["net_profit"]) for t in today_trades), 2)

    week_trades = [
        t
        for t in ordered
        if week_start.isoformat() <= t["assigned_date"] <= week_end.isoformat()
    ]
    week_pnl = round(sum(float(t["net_profit"]) for t in week_trades), 2)

    # Trailing drawdown from high-water mark of closed balance
    running = starting_balance
    hwm = starting_balance
    max_trailing_dd = 0.0
    for t in ordered:
        running = round(running + float(t["net_profit"]), 2)
        if running > hwm:
            hwm = running
        dd = round(running - hwm, 2)
        if dd < max_trailing_dd:
            max_trailing_dd = dd
    current_trailing_dd = round(current_balance - hwm, 2)

    # Consistency (%35 rule)
    daily_totals: dict[str, float] = defaultdict(float)
    for t in ordered:
        daily_totals[t["assigned_date"]] += float(t["net_profit"])

    positive_days = [(d, round(v, 2)) for d, v in daily_totals.items() if v > 0]
    if positive_days:
        best_day_date, best_day_profit = max(positive_days, key=lambda x: x[1])
    else:
        best_day_date, best_day_profit = None, 0.0

    limit_ratio = consistency_limit_pct / 100.0
    if best_day_profit <= 0:
        consistency_pct = 0.0
        consistency_violated = False
        required_min_total_profit = 0.0
        additional_profit_needed = 0.0
    elif total_net_profit <= 0:
        consistency_pct = 100.0
        consistency_violated = True
        required_min_total_profit = round(best_day_profit / limit_ratio, 2) if limit_ratio > 0 else 0.0
        additional_profit_needed = round(required_min_total_profit - total_net_profit, 2)
    else:
        consistency_pct = round((best_day_profit / total_net_profit) * 100.0, 2)
        consistency_violated = consistency_pct > consistency_limit_pct
        required_min_total_profit = round(best_day_profit / limit_ratio, 2) if limit_ratio > 0 else 0.0
        additional_profit_needed = round(
            max(0.0, required_min_total_profit - total_net_profit), 2
        )

    # Consecutive loss streak
    current_losing_streak = 0
    for t in reversed(ordered):
        if float(t["net_profit"]) < 0:
            current_losing_streak += 1
        else:
            break

    max_losing_streak = 0
    streak = 0
    for t in ordered:
        if float(t["net_profit"]) < 0:
            streak += 1
            if streak > max_losing_streak:
                max_losing_streak = streak
        else:
            streak = 0

    risk_violations = [t for t in ordered if is_trade_risk_violated(t, risk_limit)]

    # Overall win rate & profit factor
    profits = [float(t["net_profit"]) for t in ordered]
    wins = sum(1 for p in profits if p > 0)
    win_rate = round((wins / len(ordered)) * 100.0, 1) if ordered else 0.0

    return {
        "today": today_str,
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "starting_balance": starting_balance,
        "current_balance": current_balance,
        "high_water_mark": round(hwm, 2),
        "total_net_profit": total_net_profit,
        "profit_target": profit_target,
        "profit_remaining": profit_remaining,
        "profit_progress_pct": profit_progress_pct,
        "profit_target_reached": total_net_profit >= profit_target,
        "trade_count": len(ordered),
        "recommended_trades_min": rec_min,
        "recommended_trades_target": rec_target,
        "win_rate": win_rate,
        "profit_factor": _calc_profit_factor(profits),
        "daily_pnl": today_pnl,
        "daily_trade_count": len(today_trades),
        "daily_loss_personal": daily_personal,
        "daily_loss_bem": daily_bem,
        "daily_personal_breached": today_pnl <= daily_personal,
        "daily_bem_breached": today_pnl <= daily_bem,
        "weekly_pnl": week_pnl,
        "weekly_loss_limit": weekly_limit,
        "weekly_limit_breached": week_pnl <= weekly_limit,
        "current_trailing_dd": current_trailing_dd,
        "max_trailing_dd": max_trailing_dd,
        "max_trailing_dd_personal": dd_personal,
        "max_trailing_dd_bem": dd_bem,
        "trailing_dd_personal_breached": current_trailing_dd <= dd_personal,
        "trailing_dd_bem_breached": current_trailing_dd <= dd_bem,
        "single_trade_risk_limit": risk_limit,
        "risk_violation_count": len(risk_violations),
        "risk_violation_trade_ids": [t["id"] for t in risk_violations],
        "consistency_limit_pct": consistency_limit_pct,
        "consistency_pct": consistency_pct,
        "consistency_violated": consistency_violated,
        "best_day_date": best_day_date,
        "best_day_profit": best_day_profit,
        "required_min_total_profit": required_min_total_profit,
        "additional_profit_needed": additional_profit_needed,
        "consecutive_loss_limit": consec_limit,
        "current_losing_streak": current_losing_streak,
        "max_losing_streak": max_losing_streak,
        "consecutive_loss_breached": current_losing_streak >= consec_limit,
    }


def build_calendar_month(
    trades: list[dict[str, Any]],
    daily_notes: dict[str, dict[str, Any]],
    screenshots: list[dict[str, Any]],
    month_str: str,
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Build monthly calendar heatmap matrix with weekly totals and monthly summary."""
    year, month = map(int, month_str.split("-"))
    risk_limit = abs(float(settings.get("single_trade_risk_limit", 60.0)))

    trades_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in trades:
        if t["assigned_date"].startswith(f"{month_str}-"):
            trades_by_day[t["assigned_date"]].append(t)

    # Map screenshots to dates
    trade_id_to_date = {t["id"]: t["assigned_date"] for t in trades}
    screenshot_dates: set[str] = set()
    for s in screenshots:
        if s.get("date"):
            screenshot_dates.add(s["date"])
        elif s.get("trade_id") in trade_id_to_date:
            screenshot_dates.add(trade_id_to_date[s["trade_id"]])

    # Calculate max magnitude in month for normalized heatmap intensity (1..4)
    day_nets = [
        sum(float(t["net_profit"]) for t in day_trades)
        for day_trades in trades_by_day.values()
        if day_trades
    ]
    max_abs = max((abs(v) for v in day_nets), default=100.0) or 100.0

    cal = calendar.Calendar(firstweekday=0)  # Monday first
    month_weeks = cal.monthdatescalendar(year, month)

    weeks_out = []
    for week_dates in month_weeks:
        days_out = []
        week_net = 0.0
        week_trades = 0
        week_wins = 0
        week_losses = 0

        for d in week_dates:
            d_str = d.isoformat()
            in_month = d.month == month
            day_trades = trades_by_day.get(d_str, []) if in_month else []
            net = round(sum(float(t["net_profit"]) for t in day_trades), 2)
            wins = sum(1 for t in day_trades if float(t["net_profit"]) > 0)
            losses = sum(1 for t in day_trades if float(t["net_profit"]) < 0)
            has_violation = any(is_trade_risk_violated(t, risk_limit) for t in day_trades)
            note_obj = daily_notes.get(d_str, {})
            has_note = bool(note_obj.get("note") or note_obj.get("tags"))
            has_ss = d_str in screenshot_dates

            heat_level = 0
            if day_trades:
                ratio = min(1.0, abs(net) / max_abs)
                if ratio >= 0.75:
                    heat_level = 4
                elif ratio >= 0.45:
                    heat_level = 3
                elif ratio >= 0.2:
                    heat_level = 2
                else:
                    heat_level = 1

            if in_month:
                week_net += net
                week_trades += len(day_trades)
                week_wins += wins
                week_losses += losses

            days_out.append(
                {
                    "date": d_str,
                    "day": d.day,
                    "in_month": in_month,
                    "net_profit": net,
                    "trade_count": len(day_trades),
                    "wins": wins,
                    "losses": losses,
                    "has_risk_violation": has_violation,
                    "has_note": has_note,
                    "has_screenshot": has_ss,
                    "heat_level": heat_level,
                    "tone": "neutral" if not day_trades else ("profit" if net > 0 else ("loss" if net < 0 else "flat")),
                }
            )

        weeks_out.append(
            {
                "days": days_out,
                "weekly_total": {
                    "net_profit": round(week_net, 2),
                    "trade_count": week_trades,
                    "wins": week_wins,
                    "losses": week_losses,
                },
            }
        )

    month_trades = [t for t in trades if t["assigned_date"].startswith(f"{month_str}-")]
    month_profits = [float(t["net_profit"]) for t in month_trades]
    month_wins = sum(1 for p in month_profits if p > 0)
    month_net = round(sum(month_profits), 2)
    win_rate = round((month_wins / len(month_trades)) * 100.0, 1) if month_trades else 0.0
    profit_factor = _calc_profit_factor(month_profits)

    day_totals_list = [
        (d_str, round(sum(float(t["net_profit"]) for t in ts), 2))
        for d_str, ts in trades_by_day.items()
        if ts
    ]
    best_day = max(day_totals_list, key=lambda x: x[1]) if day_totals_list else None
    worst_day = min(day_totals_list, key=lambda x: x[1]) if day_totals_list else None

    return {
        "month": month_str,
        "weeks": weeks_out,
        "summary": {
            "net_profit": month_net,
            "trade_count": len(month_trades),
            "wins": month_wins,
            "losses": sum(1 for p in month_profits if p < 0),
            "win_rate": win_rate,
            "profit_factor": profit_factor,
            "best_day": {"date": best_day[0], "net_profit": best_day[1]} if best_day else None,
            "worst_day": {"date": worst_day[0], "net_profit": worst_day[1]} if worst_day else None,
        },
    }


def _group_stats(buckets: dict[str, list[dict[str, Any]]], order: list[str] | None = None) -> list[dict[str, Any]]:
    keys = order if order is not None else sorted(
        buckets.keys(),
        key=lambda k: sum(float(t["net_profit"]) for t in buckets[k]),
        reverse=True,
    )
    rows = []
    for k in keys:
        ts = buckets.get(k, [])
        profits = [float(t["net_profit"]) for t in ts]
        wins = sum(1 for p in profits if p > 0)
        losses = sum(1 for p in profits if p < 0)
        net = round(sum(profits), 2)
        loss_only = round(sum(p for p in profits if p < 0), 2)
        rows.append(
            {
                "label": k,
                "trade_count": len(ts),
                "wins": wins,
                "losses": losses,
                "win_rate": round((wins / len(ts)) * 100.0, 1) if ts else 0.0,
                "profit_factor": _calc_profit_factor(profits),
                "net_profit": net,
                "total_loss": loss_only,
                "avg_profit": round(net / len(ts), 2) if ts else 0.0,
            }
        )
    return rows


def build_analytics(
    trades: list[dict[str, Any]],
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Compute weekday, session, symbol, tag psychology breakdowns, and closed equity curve."""
    starting_balance = float(settings.get("starting_balance", 5000.0))
    ordered = sorted(trades, key=lambda t: (t["close_time"], t["id"]))

    weekday_buckets: dict[str, list[dict[str, Any]]] = {name: [] for name in WEEKDAY_TR}
    session_buckets: dict[str, list[dict[str, Any]]] = {
        "Asia": [],
        "London": [],
        "New York": [],
    }
    symbol_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    tag_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)

    equity_curve = [
        {
            "index": 0,
            "date": "Başlangıç",
            "symbol": "-",
            "net_profit": 0.0,
            "balance": starting_balance,
            "hwm": starting_balance,
        }
    ]
    running = starting_balance
    hwm = starting_balance

    for idx, t in enumerate(ordered, start=1):
        d_obj = date.fromisoformat(t["assigned_date"])
        weekday_buckets[WEEKDAY_TR[d_obj.weekday()]].append(t)

        sess = t.get("session") or "New York"
        if sess not in session_buckets:
            session_buckets[sess] = []
        session_buckets[sess].append(t)

        symbol_buckets[t["symbol"]].append(t)

        for tag in t.get("tags") or []:
            clean_tag = str(tag).strip()
            if clean_tag:
                tag_buckets[clean_tag].append(t)

        net = float(t["net_profit"])
        running = round(running + net, 2)
        if running > hwm:
            hwm = running
        equity_curve.append(
            {
                "index": idx,
                "date": t["assigned_date"],
                "symbol": t["symbol"],
                "net_profit": round(net, 2),
                "balance": running,
                "hwm": hwm,
            }
        )

    return {
        "by_weekday": _group_stats(weekday_buckets, order=WEEKDAY_TR),
        "by_session": _group_stats(session_buckets, order=["Asia", "London", "New York"]),
        "by_symbol": _group_stats(symbol_buckets),
        "by_tag": _group_stats(tag_buckets),
        "equity_curve": equity_curve,
    }
