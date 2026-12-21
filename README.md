# FeedRader — Windows MT5 Trade Journal & BEM Funding $5K Antrenman Kokpiti

**FeedRader**, Windows üzerinde yerel (`http://127.0.0.1:8000`) çalışan, MetaTrader 5 (MT5) hesabınızla otomatik senkronize olan, **BEM Funding $5K One Challenge** kurallarını anlık izleyen ve Telegram + Windows masaüstü bildirimleri gönderen kişisel alım-satım günlüğü ve antrenman kokpitidir.

---

## Özellikler

- **Otomatik MT5 Senkronizasyonu:** Uygulama açılışında, manuel **"Şimdi Senkronize Et"** butonunda ve yapılandırılabilir zaman aralığında açık MT5 terminalinden `last_sync_time` sonrasındaki **kapanmış işlemleri** çeker (telefondan açılıp kapatılan işlemler dahil).
- **Parçalı Kapanış & Net Kâr:** İşlemleri `position_id` bazında birleştirir, `BALANCE` / `CREDIT` satırlarını dışlar, açık pozisyonlardan floating zarar hesaplamaz ve net kârı `profit + commission + swap + fee` olarak hesaplar.
- **Gece Yarısı (`00:00`) Gün Atama Kuralı:** Birden fazla güne sarkan pozisyonlarda her güne düşen açık kalma süresini hesaplayarak en uzun süre açık kalınan günü `assigned_date` olarak atar.
- **Takvim Isı Haritası & Gün Detayı:** Aylık kâr/zarar yoğunluk renkleri, sağ sütunda haftalık toplamlar, aylık Win Rate / Profit Factor / En İyi & En Kötü Gün özeti; güne tıklayınca işlem listesi, `$60 (%1,2)` risk ihlali rozeti, not/etiketleme ve sürükle-bırak PNG/JPG ekran görüntüsü (`data/screenshots/YYYY-MM/`).
- **BEM Funding $5K Antrenman Paneli:** Eval `$450 (%9)` hedef çubuğu, `50/100` işlem sayacı, günlük `-$70` / `-$150`, haftalık `-$150`, Max Trailing DD (`-$150` alarm / `-$300` BEM), **%35 Consistency** kuralı + gereken minimum toplam kâr (`En İyi Gün / 0.35`) hesabı ve **4 ardışık kayıp** alarmı.
- **Telegram + Windows Bildirimleri & Zamanlayıcı:** İhlal uyarıları (anti-spam tekilleştirmeli) ve `America/New_York` saat diliminde varsayılan **NY 08:30 öncesi (08:20)** ve **Cuma kapanış** hatırlatıcıları.
- **PWA Masaüstü Uygulaması:** Chrome/Edge adres çubuğundan **"Uygulamayı Yükle"** ile bağımsız masaüstü penceresi olarak kurulabilir.

---

## 1. Windows Kurulumu

### Gereksinimler
- Windows 10 veya Windows 11
- Python 3.11+ (Windows x64)
- MetaTrader 5 Masaüstü Terminali (canlı senkronizasyon için; MT5 olmadan da **Örnek Veri Yükle** ile test edilebilir)

### Adım Adım Kurulum
1. Proje klasörüne gidin ve `.env.example` dosyasını `.env` adıyla kopyalayın:
   ```powershell
   copy .env.example .env
   ```
2. `.env` dosyasını bir metin editörü ile açıp Telegram bilgilerinizi (ve isterseniz MT5 ayarlarınızı) doldurun.
3. Klasördeki **`run.bat`** dosyasına çift tıklayın:
   - İlk çalıştırmada otomatik olarak `venv` sanal ortamını oluşturur, `requirements.txt` paketlerini kurar.
   - FastAPI sunucusunu `http://127.0.0.1:8000` adresinde başlatır ve varsayılan tarayıcınızı otomatik açar.

Manuel terminalden başlatmak isterseniz:
```powershell
.\venv\Scripts\activate
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

---

## 2. Telegram Bot Token ve Chat ID Nasıl Alınır?

1. **Bot Token Oluşturma:**
   - Telegram'da **`@BotFather`** kullanıcısını bulun ve `/newbot` komutunu gönderin.
   - Botunuza bir isim ve `_bot` ile biten kullanıcı adı verin (örn. `FeedRaderAlert_bot`).
   - Size verilen API Token'ı `.env` dosyasındaki `TELEGRAM_BOT_TOKEN=` alanına yapıştırın.
2. **Chat ID Öğrenme:**
   - Oluşturduğunuz bota Telegram üzerinden en az 1 kez **"Merhaba"** (veya `/start`) mesajı gönderin.
   - Tarayıcıda şu adresi açın (`<TOKEN>` yerine kendi token'ınızı yazın):
     `https://api.telegram.org/bot<TOKEN>/getUpdates`
   - Çıkan JSON içindeki `"chat": {"id": 123456789}` numarasını `.env` dosyasındaki `TELEGRAM_CHAT_ID=` alanına yazın.
3. FeedRader arayüzünde **Ayarlar & Hatırlatıcılar → 🔔 Test Bildirimi Gönder** butonuna basarak bağlantıyı doğrulayın.

---

## 3. MetaTrader 5 (MT5) Bağlantısı

### Seçenek A — Açık Terminale Otomatik Bağlantı (Önerilen)
1. Windows'ta MetaTrader 5 terminalinizi açın ve BEM Funding / demo hesabınıza giriş yapın.
2. `.env` dosyasındaki `MT5_PATH`, `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` alanlarını boş bırakın.
3. FeedRader açıldığında otomatik olarak açık MT5 terminaline bağlanır. Üst bardaki **"🔄 Şimdi Senkronize Et"** butonuyla da istediğiniz an senkronize edebilirsiniz.

### Seçenek B — Belirli Terminal Yolu ile Bağlantı
Birden fazla MT5 kurulumunuz varsa `.env` içinde terminal yolunu belirtin:
```env
MT5_PATH=C:\Program Files\MetaTrader 5\terminal64.exe
MT5_LOGIN=12345678
MT5_PASSWORD=Sifreniz
MT5_SERVER=Broker-Demo
```

> **Not:** MT5 henüz kurulu veya açık değilse bile arayüzün üstündeki **"🧪 Örnek Veri Yükle"** butonuna tıklayarak tüm BEM kurallarını, ısı haritasını, parça kapanışları ve gece yarısını geçen işlem mantığını anında test edebilirsiniz.

---

## 4. PWA ("Uygulama Olarak Yükle")

1. `http://127.0.0.1:8000` adresini Google Chrome veya Microsoft Edge ile açın.
2. Üst sağdaki **"📲 Uygulamayı Yükle"** butonuna veya tarayıcı adres çubuğunun sağındaki yükleme simgesine tıklayın.
3. FeedRader Windows Başlat Menüsü / Masaüstüne bağımsız bir uygulama kısayolu olarak eklenecektir.
