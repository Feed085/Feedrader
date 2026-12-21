# Cloud XAUUSD AI Sinyal Botu (GitHub Actions — MT5'siz 7/24)

Bilgisayarınız kapalıyken de XAUUSD yapısını (Swing High/Low, Trend, FVG, Likidite Alımı) takip edip Telegram'a sinyal ve sonuç (`TP_HIT` / `SL_HIT` / `EXPIRED`) bildiren bulut modülüdür. Yerel MT5, BEM paneli ve takvim özelliklerine dokunmaz.

---

## Nasıl Çalışır?
- **Veri Kaynağı:** Ücretsiz `yfinance` (`GC=F` altın vadeli `5m`, `15m`, `1h`). *(İsteğe bağlı yedek olarak `TWELVE_DATA_API_KEY` secret eklenirse `XAU/USD` spot fallback devreye girer.)*
- **Analiz Motoru:** Mevcut [backend/xauusd_analyzer.py](backend/xauusd_analyzer.py) ve [backend/signal_engine.py](backend/signal_engine.py) mantığını doğrudan yeniden kullanır.
- **Zamanlama:** Hafta içi (Pzt–Cum) **15 dakikada bir** çalışır; hafta sonu atlanır.
- **Gölge Günlük (State Persistence):** Bekleyen ve sonuçlanan tüm sinyaller repo içindeki `data/cloud_signal_journal.json` ve `data/cloud_signal_journal.csv` dosyalarında saklanır.
- **Fiyat Farkı Notu:** `GC=F` vadeli fiyatı ile spot `XAUUSD` arasında küçük bir fark (basis) olabilir; her Telegram sinyal mesajında bu not yer alır.

---

## Kurulum & İlk Test
Mevcut `TELEGRAM_BOT_TOKEN` ve `TELEGRAM_CHAT_ID` GitHub Secrets anahtarlarınızı otomatik kullanır (ekstra secret eklemeniz gerekmez).

1. Değişiklikleri GitHub'a gönderin:
   ```powershell
   git push
   ```
2. **`https://github.com/Feed085/Feedrader/actions`** adresini açın.
3. Sol menüden **Cloud XAUUSD AI Signal Bot** iş akışını seçin.
4. Sağ üstten **Run workflow** butonuna basın (`dry_run: false` → gerçek Telegram testi; `true` → sadece log testi).
5. Sonuçları ve günlük geçmişini Actions loglarından veya repodaki `data/cloud_signal_journal.csv` dosyasından takip edebilirsiniz.
