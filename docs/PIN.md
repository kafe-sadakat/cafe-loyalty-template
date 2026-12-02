# Telefonla girişte PIN (SMS'siz hesap koruması)

SMS doğrulaması kapalıyken (`OTP_MODE=off`) yalnızca telefon numarasıyla giriş yapılırsa, numarayı bilen herkes o
müşterinin hesabına girip damgalarını ve ödüllerini kullanabilir. PIN bunu SMS göndermeden önler: müşteri kayıtta 4
haneli bir PIN belirler; numarası başka bir cihazdan girilirse PIN sorulur.

Kod: `app/services/pin.py`; kapı `loyalty.get_or_create_customer_with_device` içinde, SMS kapısının hemen yanında.
Testler: `tests/test_pin_login.py`.

## 1. Ayar (.env)

| `PIN_MODE` | Davranış |
|---|---|
| `auto` (varsayılan) | `OTP_MODE=off` iken PIN zorunlu; SMS doğrulaması açıkken PIN istenmez (numarayı SMS doğrular). |
| `required` | Her zaman PIN (SMS doğrulamasıyla birlikte de). |
| `off` | PIN yok — eski davranış, önerilmez. |

Geçersiz değerde uygulama açılmaz.

## 2. Akış

Müşteri giriş uçları (`/api/auth/login`, `/api/card-lookup`, `/api/me/identify`, kayıt alanlı `/api/claim`) SMS
akışındaki gibi çalışır: PIN gerekiyorsa HTTP 200 ile `pin_*` durumu döner, istemci **aynı isteği** `pin` alanıyla
yeniden gönderir.

| Durum | Ne zaman | İstemci |
|---|---|---|
| `pin_setup_required` | Yeni kayıt (ya da kasada sıfırlamadan sonra) | 4 haneli PIN belirletir, isteği `pin` ile yollar |
| `pin_required` | Kayıtlı numara, bu müşteriye bağlı olmayan cihaz | PIN sorar |
| `pin_invalid` (`attempts_left`) | PIN yanlış | Tekrar sorar |
| `pin_weak` | Yeni PIN 4 rakam değil ya da kolay tahmin edilir (1234, 1111, 4321 …) | Başka PIN ister |
| `pin_locked` (`retry_after`) | 5 hatalı deneme → 15 dk kilit; aynı bağlantıdan saatte 20 hatalı deneme | Bekletir |
| `pin_not_set` | Hesabın PIN'i yok (özellikten önce açılmış) ve cihaz bağlı değil | Kasaya yönlendirir |

Her yanıtta `message` (müşteriye gösterilecek Türkçe metin) ve `pin_length: 4` vardır. Bağlı cihaz PIN sormaz.
Rıza (`consent_required`) ve ad-soyad denetimi PIN'den önce gelir: eksik formda PIN istenmez.

## 3. Kasada sıfırlama

- **Kasa** `/personel` → müşteri kartında **🔑 PIN'i sıfırla** (`POST /api/staff/pin-reset {customer_id}`).
- **Müdür** `/mudur` → müşteri satırında aynı düğme (`POST /api/admin/customers/{id}/pin-reset`).

Görevli müşterinin kimliğini görerek sıfırlar; mevcut PIN ve kilit silinir, müşteri **15 dakika içinde** herhangi bir
telefondan numarasını girip yeni PIN belirler. Süre dolarsa `pin_not_set` döner, yeniden sıfırlanır. Kasada / müdür
panelinde yeni eklenen müşteri için de aynı 15 dakikalık pencere kendiliğinden açılır. İşlem denetim günlüğüne ve
personel işlem günlüğüne yazılır.

## 4. Oturum açıkken PIN belirleme / değiştirme

`POST /api/me/pin {"new_pin": "4826", "current_pin": "<varsa>"}` (cihaz belirteciyle). PIN'i olan hesapta mevcut PIN
istenir; hatalı denemeler girişteki kilide sayılır. `GET /api/home-data` → `pin_enabled` (kurulumda PIN var mı) ve
`customer.pin_set` (telefonlu hesabın PIN'i var mı; Google hesabında `null`). PIN'i olmayan eski hesap kendi bağlı
cihazından bu uçla PIN belirleyebilir — uygulama Profil'de bunu önerir.

## 5. Güvenlik

- PIN düz yazılmaz: müşteri başına 16 baytlık tuz + sunucu anahtarı (`SECRET_KEY`) ile türetilen anahtarla
  PBKDF2-SHA256 (120 000 tur). Veritabanı tek başına sızsa bile 4 haneli PIN'ler anahtar olmadan denenemez.
- Karşılaştırma sabit zamanlıdır; PIN günlüğe yazılmaz.
- Müşteri başına 5 hatada 15 dakika kilit; bağlantı (IP) başına saatte 20 hatalı deneme sınırı farklı numaralara
  yayılan tahmini de durdurur.
- Hesap silinince PIN satırı da silinir.
- Google ile açılan hesaplar PIN kullanmaz (kimliği Google doğrular).
