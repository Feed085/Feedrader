# Bilgisayar Kapalıyken 7/24 Telegram Bildirimleri (VPS Rehberi)

FeedRader'da iki tür bildirim vardır:

1. **Zamanlı Hatırlatıcılar (`NY 08:20`, `Cuma Kapanış`):**
   - **GitHub Actions** ile bilgisayarınız kapalıyken **ücretsiz** çalışır ([CLOUD_REMINDERS.md](CLOUD_REMINDERS.md)).
2. **Canlı MT5 İşlem & Limit Bildirimleri (Kapanan her işlem + BEM `$100K` ihlalleri):**
   - Resmi `MetaTrader5` kütüphanesi çalışan bir **Windows MT5 terminali** gerektirdiği için, ev bilgisayarınız kapalıyken bu bildirimlerin 7/24 gelmesi için ucuz/ücretsiz bir **Windows VPS** kullanılır.

---

## Windows VPS'te 5 Dakikalık Kurulum

1. Bir **Windows VPS**'e Uzak Masaüstü (RDP) ile bağlanın (ör. Oracle Cloud / AWS / Azure / Contabo vb.).
2. VPS'e şunları kurun:
   - **MetaTrader 5** → hesabınıza giriş yapın ve açık bırakın.
   - **Python 3.11+** (kurulumda *Add Python to PATH* işaretli olsun).
3. `FeedRader` klasörünü (ve kendi `.env` dosyanızı) VPS'e kopyalayın veya `git clone https://github.com/Feed085/Feedrader.git` ile çekip `.env` dosyanızı oluşturun.
4. `run.bat` dosyasını bir kez çalıştırıp `venv` kurulumunun tamamlandığını ve MT5'in **Bağlı** göründüğünü doğrulayın.
5. VPS yeniden başlasa bile otomatik açılması için [scripts/install_autostart.bat](scripts/install_autostart.bat) dosyasına çift tıklayın.

---

## Özet Kontrol Listesi
- [ ] GitHub `Feed085/Feedrader` deposuna `main` dalı gönderildi.
- [ ] GitHub → **Settings → Secrets and variables → Actions** altına `TELEGRAM_BOT_TOKEN` ve `TELEGRAM_CHAT_ID` eklendi.
- [ ] **Actions → FeedRader Telegram Reminders → Run workflow** ile test mesajı alındı.
- [ ] (İsteğe bağlı, 7/24 MT5 işlem bildirimi için) Windows VPS'te MT5 + `FeedRader` çalışır durumda.
