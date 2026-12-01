# Portföy Takip — local dashboard

Seeking Alpha Holdings görünümü tarzında, tamamen bilgisayarında çalışan portföy takibi.

## Çalıştırma
- **Windows:** `start.bat` (ilk çalıştırmada sanal ortamı kurar, tarayıcıyı açar)
- **macOS/Linux:** `./start.sh` → http://127.0.0.1:8000

Python 3.10+ gerekir.

## Yapı
```
backend/
  main.py              API + arayüzü sunar (FastAPI)
  db.py                SQLite şeması (data/portfolio.db)
  engine.py            İşlemlerden pozisyon, K/Z ve geçmiş grafik serisini hesaplar
  excel_sync.py        Her değişiklikte data/portfolio.xlsx'i yeniden yazar; export'ları üretir
  providers/
    __init__.py        MARKETS tablosu (yeni piyasa = yeni satır)
    base.py            PriceProvider arayüzü
    yfinance_provider.py  Ücretsiz Yahoo Finance verisi (~15 dk gecikmeli olabilir)
frontend/              index.html, app.js, style.css, vendor/chart.js (CDN gerekmez)
data/                  portfolio.db + portfolio.xlsx (otomatik oluşur)
```

## Temel kurallar
- **Tek doğru kaynak işlem kaydıdır.** Pozisyonlar, ortalama maliyet, gerçekleşen/açık K/Z hep işlemlerden hesaplanır; hiçbir şey elle tutulmaz.
- Maliyet yöntemi: **ortalama maliyet** (Seeking Alpha ile aynı). Komisyon alımda maliyete eklenir, satışta gelirden düşülür.
- Eldekinden fazla satış (herhangi bir tarihte) reddedilir; bu kontrol düzenleme ve silmede de çalışır.
- **Ağırlık = pozisyon değeri / toplam değer.**

## Excel
- `data/portfolio.xlsx` her ekleme/düzenleme/silmeden sonra arka planda güncellenir (İşlemler + her portföy için Pozisyon sayfası).
  Dosya Excel'de açıkken Windows kilitlediği için o durumda `portfolio.latest.xlsx` yazılır.
- Üst bardaki **Excel / CSV** düğmeleri seçili portföyü indirir.

## Yeni piyasa eklemek (ör. BIST)
`providers/__init__.py` içindeki `ENABLED_MARKETS` listesine `"BIST"` ekle. Şema, hesaplama ve arayüz değişmez.
Farklı para birimli piyasalar karışık portföyde toplanmadan önce döviz çevrimi eklenmeli (sonraki adım).
