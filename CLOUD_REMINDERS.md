# Bulut Telegram Hatırlatıcıları (GitHub Actions)

Bilgisayarınız kapalıyken bile **New York 08:20** ve **Cuma Kapanış** uyarılarının telefonunuza gelmesi için ücretsiz **GitHub Actions** zamanlayıcısı eklenmiştir.

---

## 1. Dosyaları GitHub'a Yükleme

`.gitignore` dosyası `.env`, `venv/` ve `data/` klasörlerini korur (gizli token'larınız ve işlemleriniz GitHub'a yüklenmez). Proje klasöründe şu komutları çalıştırın:

```powershell
git init
git add .
git commit -m "FeedRader ve GitHub Actions bulut hatirlaticilari"
git branch -M main
git remote add origin https://github.com/<KULLANICI_ADINIZ>/FeedRader.git
git push -u origin main
```

*(Gizli kalmasını isterseniz GitHub'da repoyu **Private** olarak açabilirsiniz; Private repolarda da GitHub Actions ücretsiz çalışır.)*

---

## 2. Telegram Secrets Ekleme

1. GitHub'da reponuzu açın ve üst menüden **Settings** sekmesine tıklayın.
2. Sol menüden **Secrets and variables → Actions** bölümüne girin.
3. **New repository secret** butonuna tıklayıp şu iki anahtarı tek tek ekleyin:
   - `TELEGRAM_BOT_TOKEN` → `@BotFather` üzerinden aldığınız bot token'ı
   - `TELEGRAM_CHAT_ID` → Kendi Telegram Chat ID numaranız

---

## 3. İlk Test Mesajını Gönderme

1. GitHub reponuzda üst menüden **Actions** sekmesine tıklayın.
2. Sol listeden **FeedRader Telegram Reminders** iş akışını seçin.
3. Sağ üstteki **Run workflow** açılır menüsüne tıklayın:
   - `reminder_type` olarak `ny_open` veya `friday_close` seçin.
   - Yeşil **Run workflow** butonuna basın.
4. Yaklaşık 10–15 saniye içinde telefonunuzdaki Telegram botundan mesaj gelecektir.

---

## Zamanlama Notu
- **New York 08:30 öncesi (`08:20` NY):** Hafta içi her gün (Pzt–Cum), yaz saati (EDT) ve kış saati (EST) farkını otomatik algılayarak tam NY `08:20` penceresinde 1 kez gönderir.
- **Cuma Kapanış (`16:00` NY):** Her Cuma piyasa kapanışından ~1 saat önce gönderir.
