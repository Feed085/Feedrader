# Skill: TP1 + Breakeven (Dinamik Çıkış Simülatörü)

> **Mod:** Salt okunur gölge simülatör & etiketleyici (`shadow / read-only`).  
> **Etki:** Mevcut sabit `1:2 R:R` gerçek çıkış (`SL_HIT` / `TP_HIT` / `EXPIRED`) mantığına **dokunmaz** ve hiçbir sinyali bloke etmez; yalnızca `skill_tags.tp1_breakeven` altında gölge plan/simülasyon üretir.

## 1. Amaç

Sabit `1:2 R:R` çıkış stratejisine dokunmadan, **%50 kısmi kapanış (TP1 = 1.0R) + Breakeven (BE)** dinamik çıkışının her işlemde klasik sonuca göre üreteceği `delta_r` farkını deterministik ve yoruma kapalı kurallarla ölçmek.

## 2. Plan Kuralları (`evaluate_tp1_breakeven_plan`)

- **Sabit Risk (`1R`):** `R = |entry_price - sl_price|` (`R > 0` olmalı).
- **TP1 Seviyesi (`tp1_rr = 1.0` varsayılan, parametrik):**
  - `BUY`: `tp1_price = entry_price + tp1_rr * R`
  - `SELL`: `tp1_price = entry_price - tp1_rr * R`
  - *(Not: Varsa en yakın likidite/swing seviyesi ayrıca not edilebilir; birincil simülasyon `1.0R` kullanır.)*
- **Kısmi Kapanış Oranı (`partial_close_pct = 0.5` varsayılan):**
  - TP1 vurulduğunda pozisyonun **%50'si** kapatılır (`+0.5R` realize edilir).
- **Breakeven (`BE`) Taşıma:**
  - TP1 vurulduğunda kalan **%50** pozisyonun stop seviyesi `be_sl_price = entry_price` değerine çekilir.
- **TP2 Hedefi:**
  - Mevcut sabit hedef korunur (`tp2_price = tp_price`).

## 3. Simülasyon ve Çıkış Senaryoları (`simulate_tp1_breakeven_outcome`)

`created_at` bilgisinden **kesinlikle sonra** açılan mumlar sırayla taranır (konservatif çakışma önceliği: aynı mumda hem stop hem hedef görülürse önce stop sayılır).

| `outcome_tag` | Koşul | `shadow_r` |
| --- | --- | :---: |
| `SL_BEFORE_TP1` | TP1 görülmeden önce orijinal `sl_price` vuruldu (veya TP1 ile aynı mumda çakıştı) | `-1.0R` |
| `TP1_THEN_BE` | TP1 vuruldu, ardından kalan `%50` pozisyon `entry_price` (BE) seviyesinde stop oldu (veya TP2 ile aynı mumda çakıştı) | `+0.5R` (`0.5 × 1.0R + 0.5 × 0.0R`) |
| `TP1_THEN_TP2` | TP1 vuruldu, ardından kalan `%50` pozisyon `tp2_price` hedefine ulaştı | `+1.5R` (`0.5 × 1.0R + 0.5 × 2.0R`) |
| `TP1_THEN_EXPIRED` | TP1 vuruldu ancak süre içinde ne BE ne TP2 vuruldu | `0.5 × tp1_rr + 0.5 × kalan_R` (son kapanıştan) |
| `EXPIRED_NO_TP1` | Süre içinde ne SL ne TP1 vuruldu | Son kapanıştan `R` hesabı (veya `0.0R` fallback) |
| `INSUFFICIENT_DATA` | Eksik/yetersiz veya hatalı sinyal/mum verisi | `0.0R` (`delta_r = 0.0`) |

### `delta_r` Hesabı
```text
delta_r = round(shadow_r - classic_r, 4)
```
- `classic_r`: sinyalde `pnl_r` varsa o değer; yoksa simüle edilen klasik `SL_HIT (-1.0)` / `TP_HIT (tp2_rr)` / `EXPIRED (0.0)`.

## 4. Çıktı Şemaları

### Plan (`evaluate_tp1_breakeven_plan`)
- `tp1_price` (`float | None`)
- `tp1_rr` (`float`, varsayılan `1.0`)
- `partial_close_pct` (`float`, varsayılan `0.5`)
- `be_sl_price` (`float | None`, `entry_price`)
- `tp2_price` (`float | None`, `tp_price`)

### Simülasyon (`simulate_tp1_breakeven_outcome`)
- `outcome_tag` (`str`)
- `tp1_hit` (`bool`)
- `tp1_hit_at` (`str | None`)
- `be_triggered` (`bool`)
- `shadow_r` (`float`)
- `classic_r` (`float`)
- `delta_r` (`float`)
