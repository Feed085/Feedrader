# Skill: Çoklu Zaman Dilimi & Rejim Uyum (H4-H1-M15)

> **Mod:** Salt okunur gölge skorlayıcı ve etiketleyici (`shadow / read-only`).  
> **Etki:** Hiçbir sinyali bloke etmez; mevcut sinyal üretim kurallarına, çıkış mantığına ve aktif filtrelere **dokunmaz**. Yalnızca `skill_tags.mtf_regime_alignment` altında tanısal meta veri üretir.

## 1. Amaç

`COUNTER_TREND_OR_REGIME_TRAP` kaynaklı stopları erken tespit edip ölçebilmek için her aday sinyalin **H4 / H1 / M15** trend ve rejim uyumunu deterministik bir `0–100` skor ve etiket ile sınıflandırmak.

## 2. Zaman Dilimi Yapısı

- **H4:** Ana rejim / üst zaman dilimi bias (`h4_bias`)
- **H1:** Ara trend (`h1_bias`)
- **M15:** Kısa vadeli momentum / onay (`m15_bias`)

## 3. Trend Belirleme (Varsayılan / Parametrik)

Her zaman diliminde mumlar temizlenir (`open/high/low/close` sayısal, `NaN` hariç). En az **5** geçerli mum gerekir; aksi halde ilgili zaman dilimi veri yok (`None`) kabul edilir.

1. **EMA20 vs EMA50** (varsayılan `ema_fast=20`, `ema_slow=50`, mum sayısı `>= ema_slow` ise):
   - `|EMA20 - EMA50| <= |EMA50| * 0.0001` → **`NEUTRAL`** (yatay/düz piyasa)
   - `EMA20 > EMA50` → **`BULLISH`**
   - `EMA20 < EMA50` → **`BEARISH`**
2. **Son Swing Yönü** (`5 <= mum sayısı < ema_slow` ise, varsayılan `swing_lookback=2`):
   - Son iki pivot tepe ve dip `HH + HL` → **`BULLISH`**
   - Son iki pivot tepe ve dip `LH + LL` → **`BEARISH`**
   - Diğer durumlar → **`NEUTRAL`**
3. **H4 Eksikliği (`h4_available: false`):**
   - H4 mum verisi yoksa veya yetersizse çökmez; `h4_available = false`, `h4_bias = null` döner ve skor H1/M15 üzerinden güvenli şekilde hesaplanır (H4 katkısı nötr/eksik olarak `+20` alınır).

## 4. Rejim Uyum Puanı (`0–100`)

Aday sinyal yönü `BUY` için uyumlu trend `BULLISH`, ters trend `BEARISH`; `SELL` için uyumlu trend `BEARISH`, ters trend `BULLISH` kabul edilir.

| Zaman Dilimi | Uyumlu | Ters | Nötr / Eksik |
| :---: | :---: | :---: | :---: |
| **H4** | `+45` | `0` | `+20` |
| **H1** | `+35` | `0` | `+15` |
| **M15** | `+20` | `0` | `+10` |

## 5. Etiketler (`regime_label`)

Öncelik sırası (yukarıdan aşağıya):
1. **`INSUFFICIENT_DATA`:** Geçersiz yön veya hiçbir zaman diliminde yeterli mum verisi yok (`regime_score = 0`, `regime_passed = false`).
2. **`COUNTER_TREND_TRAP`:** Sinyal yönü `H4` veya `H1` ile doğrudan çelişiyor (`is_counter_trend_trap = true`, örn. `BUY` + H4 `BEARISH`).
3. **`RANGE_OR_CHOP`:** En az 2 zaman dilimi `NEUTRAL`.
4. **`FULL_ALIGNMENT`:** `regime_score >= 80` ve `H4`/`H1` ters değil.
5. **`PARTIAL_ALIGNMENT`:** `50 <= regime_score < 80`.

## 6. Gölge Onay (`regime_passed`)

```text
regime_passed = (regime_label != "INSUFFICIENT_DATA")
                AND (regime_label != "COUNTER_TREND_TRAP")
                AND (regime_score >= 65)
```

## 7. Çıktı Şeması

| Alan | Tip | Açıklama |
| --- | --- | --- |
| `h4_bias` | `str \| None` | `"BULLISH"`, `"BEARISH"`, `"NEUTRAL"` veya `None` |
| `h1_bias` | `str \| None` | `"BULLISH"`, `"BEARISH"`, `"NEUTRAL"` veya `None` |
| `m15_bias` | `str \| None` | `"BULLISH"`, `"BEARISH"`, `"NEUTRAL"` veya `None` |
| `h4_available` | `bool` | H4 verisi yeterli ve değerlendirildi mi |
| `regime_score` | `int` | `0–100` arası rejim uyum puanı |
| `regime_label` | `str` | `FULL_ALIGNMENT`, `PARTIAL_ALIGNMENT`, `COUNTER_TREND_TRAP`, `RANGE_OR_CHOP`, `INSUFFICIENT_DATA` |
| `is_counter_trend_trap` | `bool` | `H4` veya `H1` ile doğrudan çelişki var mı |
| `regime_passed` | `bool` | Gölge onay sonucu |
