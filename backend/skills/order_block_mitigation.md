# Skill: Order Block (OB) + Mean Threshold Mitigation

> **Mod:** Salt okunur gölge etiketleyici (`shadow / read-only`).  
> **Etki:** Hiçbir sinyali bloke etmez; yalnızca `skill_tags.order_block_mitigation` altında tanısal meta veri üretir.

## 1. Amaç

Bir aday sinyal (`BUY` veya `SELL`) üretildiğinde, fiyatın arkasındaki en yakın geçerli **Smart Money Concepts (SMC) Order Block** bölgesini belirlemek ve fiyatın bu bölgeye geri çekilip çekilmediğini (**mitigation / retest**) deterministik kurallarla ölçmek.

## 2. Deterministik Kurallar

### 2.1 Zaman Dilimi Önceliği
1. Önce `M5` mumları taranır. Geçerli bir Order Block bulunursa `ob_timeframe = "M5"` olarak döner.
2. `M5` üzerinde bulunamazsa `M15` mumları taranır (`ob_timeframe = "M15"`).
3. Her iki zaman diliminde de en az **5 geçerli mum** yoksa veya girdi eksik/hatalıysa çökmez; `ob_found = false`, `ob_mitigated = false`, `ob_passed = false` ve seviyeler `null` döner.

### 2.2 Impulse (İtki) Mumu Tespiti
Son `recent_bars` (varsayılan `25`) mum sondan başa doğru taranır. İndeksi `i` olan mumun geçerli bir **impulse** mumu sayılması için:
- **Gövde yönü:** `BUY` için `close > open`, `SELL` için `close < open`.
- **Ortalama gövde oranı:** Önceki `min(impulse_lookback, i)` (varsayılan `10`, en az `3`) mumun ortalama gövde büyüklüğü (`|close - open|`) `avg_body > 0` olmalı ve:
  $$|\text{close}_i - \text{open}_i| \ge 1.5 \times \text{avg\_body}$$

### 2.3 Order Block Mumu (Impulse Öncesi Son Ters Yönlü Mum)
Impulse mumu `i`'den hemen önceki en fazla `max_ob_gap` (varsayılan `3`) mum içinde geriye doğru ilk ters yönlü mum `j` seçilir:
- **Bullish OB (`BUY`):** `close[j] < open[j]` (son düşüş mumu).
- **Bearish OB (`SELL`):** `close[j] > open[j]` (son yükseliş mumu).
- Sıfır aralıklı (`high == low`) mumlar atlanır.

### 2.4 Bölge Seviyeleri (Tam Mum Aralığı)
- **Bullish OB (`BUY`):**
  - `ob_proximal = high[j]` *(yakın kenar / bölge girişi)*
  - `ob_distal = low[j]` *(uzak kenar / geçersizlik seviyesi)*
  - `ob_mean_threshold = (ob_proximal + ob_distal) / 2` *(%50 denge seviyesi)*
- **Bearish OB (`SELL`):**
  - `ob_proximal = low[j]` *(yakın kenar / bölge girişi)*
  - `ob_distal = high[j]` *(uzak kenar / geçersizlik seviyesi)*
  - `ob_mean_threshold = (ob_proximal + ob_distal) / 2` *(%50 denge seviyesi)*

### 2.5 Mitigation (Geri Test) ve Geçersizlik (Invalidation)
Impulse mumu sonrası tüm mumlar (`k = i + 1 .. n - 1`) incelenir:
- **Invalidation (gövde kapanışı distal dışına çıkarsa):**
  - `BUY`: `close[k] < ob_distal` → `ob_invalidated = true`
  - `SELL`: `close[k] > ob_distal` → `ob_invalidated = true`
- **Mitigation (geri çekilme):**
  - `BUY`: `low[k] <= ob_proximal` (veya aday `entry <= ob_proximal`)
  - `SELL`: `high[k] >= ob_proximal` (veya aday `entry >= ob_proximal`)
  - **Mean Threshold dokunuşu:** `BUY` için `low[k] <= ob_mean_threshold`, `SELL` için `high[k] >= ob_mean_threshold` ise `ob_mitigation_depth = "mean_threshold"`, yalnızca proximal dokunulduysa `"proximal"`.
- Öncelik: Geçersiz kılınmamış en yakın OB tercih edilir; yalnızca geçersiz kılınmış OB varsa en yakın olanı `ob_invalidated = true` ve `ob_passed = false` ile raporlanır.

### 2.6 Gölge Onay Sonucu (`ob_passed`)
```text
ob_passed = ob_found AND ob_mitigated AND NOT ob_invalidated
```

## 3. Çıktı Şeması

| Alan | Tip | Açıklama |
| --- | --- | --- |
| `ob_found` | `bool` | Geçerli bir OB mumu bulundu mu |
| `ob_proximal` | `float \| None` | OB yakın kenarı (BUY: `high`, SELL: `low`) |
| `ob_distal` | `float \| None` | OB uzak kenarı (BUY: `low`, SELL: `high`) |
| `ob_mean_threshold` | `float \| None` | OB %50 Mean Threshold seviyesi |
| `ob_mitigated` | `bool` | Fiyat en az `ob_proximal` seviyesine geri çekildi mi |
| `ob_passed` | `bool` | Gölge onay sonucu (`found and mitigated and not invalidated`) |
| `ob_timeframe` | `str \| None` | `"M5"` veya `"M15"` |
| `ob_direction` | `str \| None` | `"BUY"` veya `"SELL"` |
| `ob_time` | `str \| None` | OB mumunun zaman damgası |
| `ob_impulse_ratio` | `float \| None` | İtki mumunun ortalama gövdeye oranı |
| `ob_mitigation_depth` | `str \| None` | `"mean_threshold"`, `"proximal"` veya `None` |
| `ob_mitigated_at` | `str \| None` | İlk geri test mumunun zaman damgası |
| `ob_invalidated` | `bool` | Gövde kapanışı distal dışına çıktı mı |
