from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from backend import stop_autopsy


def main() -> int:
    report = stop_autopsy.run_stop_autopsy()
    md_path, json_path = stop_autopsy.write_reports(report)
    base = report["baseline"]

    print(
        f"FeedRader Stop Otopsisi | Kapali: {base['closed_total']} "
        f"({base['tp_hit']} TP / {base['sl_hit']} SL | WR %{base['win_rate']:.1f} | Net {base['net_r']:+.1f}R)"
    )
    print("-" * 92)
    print(f"{'Neden Etiketi':30s} {'SL':>4s} {'Pay%':>7s} {'TP':>4s} {'WR%':>7s} {'NetR':>8s} {'CF NetR':>9s} {'DeltaR':>8s}")
    print("-" * 92)
    for row in report["by_tag"]:
        print(
            f"{row['tag']:30s} {row['count']:4d} {row['sl_share_pct']:6.1f}% {row['tp_count']:4d} "
            f"{row['win_rate']:6.1f}% {row['net_r']:+7.1f}R {row['counterfactual_net_r']:+8.1f}R {row['counterfactual_delta_r']:+7.1f}R"
        )
    print("-" * 92)
    print("Top 3 Kaybettiren Kombinasyon:")
    for idx, c in enumerate(report["top_3_combinations"], 1):
        print(
            f"  {idx}. {c['combination']} | {c['count']} SL / {c['tp_count']} TP "
            f"(WR %{c['win_rate']:.1f}) | Net {c['net_r']:+.1f}R -> Delta {c['counterfactual_delta_r']:+.1f}R"
        )
    print(f"\nRaporlar kaydedildi: {md_path} | {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
