# FeedRader Stop Otopsisi Raporu

- **Oluşturulma (UTC):** `2026-12-30T18:17:25.425776+00:00`
- **Kapanmış Toplam (`TP+SL`):** **79** (`29 TP_HIT` / `50 SL_HIT` · **%36.7 Win Rate** · **+8.0R** / **$+4,000.00**)
- **Cloud:** `22 TP / 39 SL` (**%36.1**, `+5.0R`) | **Yerel:** `7 TP / 11 SL` (**%38.9**, `+3.0R`)

## 1. Neden Etiketi Kırılımı ve Counterfactual Simülasyon

| Neden Etiketi | `SL_HIT` | SL Payı (%) | `TP_HIT` | Win Rate | Grup Net `R` | Filtrelenseydi Net `R` | Delta `R` |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `COUNTER_TREND_OR_REGIME_TRAP` | 19 | %38.0 | 6 | %24.0 | -7.0R | +15.0R | +7.0R |
| `EXCESSIVE_DISPLACEMENT` | 7 | %14.0 | 2 | %22.2 | -3.0R | +11.0R | +3.0R |
| `FAST_WHIPSAW` *(tanısal)* | 26 | %52.0 | 12 | %31.6 | -2.0R | +10.0R | +2.0R |
| `ASIA_LOW_LIQ` | 12 | %24.0 | 5 | %29.4 | -2.0R | +10.0R | +2.0R |
| `WIDE_SL` | 8 | %16.0 | 4 | %33.3 | +0.0R | +8.0R | -0.0R |
| `NEWS_VOLATILITY` | 2 | %4.0 | 1 | %33.3 | +0.0R | +8.0R | -0.0R |
| `TIGHT_SL` | 23 | %46.0 | 15 | %39.5 | +7.0R | +1.0R | -7.0R |

## 2. En Çok Kaybettiren Top 3 Kombinasyon (Filtrelenebilir)

| # | Kombinasyon | `SL_HIT` | `TP_HIT` | Win Rate | Grup Net `R` | Filtrelenseydi Net `R` | Delta `R` |
| :---: | --- | :---: | :---: | :---: | :---: | :---: | :---: |
| 1 | `COUNTER_TREND_OR_REGIME_TRAP + EXCESSIVE_DISPLACEMENT` | 4 | 0 | %0.0 | -4.0R | +12.0R | +4.0R |
| 2 | `WIDE_SL + BUY` | 6 | 1 | %14.3 | -4.0R | +12.0R | +4.0R |
| 3 | `ASIA_LOW_LIQ + COUNTER_TREND_OR_REGIME_TRAP` | 10 | 3 | %23.1 | -4.0R | +12.0R | +4.0R |

## 3. Gölge Takip (`shadow_signals`) Özeti

- **Toplam Engellenen Aday:** `176` (`114 SHADOW_SL_HIT` kurtarılan / `51 SHADOW_TP_HIT` kaçan / `11 SHADOW_PENDING` · **%69.1 saved_rate**)

| `block_reason` | Toplam | `SHADOW_SL_HIT` | `SHADOW_TP_HIT` | `SHADOW_PENDING` | `saved_rate` |
| --- | :---: | :---: | :---: | :---: | :---: |
| `BLOCKED_COUNTER_TREND_NO_MSS` | 52 | 34 | 16 | 2 | %68.0 |
| `BLOCKED_NO_DISPLACEMENT_MSS` | 75 | 53 | 21 | 1 | %71.6 |
| `BLOCKED_NO_SWEEP` | 49 | 27 | 14 | 8 | %65.9 |
