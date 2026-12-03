# İşletme konumu ve sektörü

Müdür panelinde işletmenin **il / ilçe / açık adres / haritadaki konumu** ve **sektörü** girilir. Mührüm mobil
uygulaması bu bilgiyle işletmeyi keşfet listesinde, haritada, "yakınımdaki" sıralamasında gösterir ve yol tarifi verir.
Merkezi işletme dizini de aynı bilgiyi `/api/public-info` ile toplar.

Kod: `app/services/location.py` · panel kartı `templates/mudur.html` `#card-location` + `static/js/location_picker.js` ·
il/ilçe verisi `static/data/tr_il_ilce.json` (81 il, 973 ilçe, il merkezi koordinatı) · testler `tests/test_location.py`.

## Panel (Ayarlar → "Konum ve Sektör")
- **Sektör:** `food_coffee` (Yeme-içme) / `local_shop` (Bakım & esnaf) / boş (uygulamada her listede görünür).
- **İl → İlçe:** açılır listeler; ilçe seçilen ile bağlı olmalı.
- **Açık adres:** en fazla 200 karakter, boşluklar sadeleştirilir.
- **Harita:** iğne hep ortadadır, harita sürüklenir (fare / dokunmatik), + / − ya da tekerlekle yakınlaşır.
  - **Konumumu kullan:** tarayıcı konumu (işletmedeyken en doğrusu). Konum yalnızca forma yazılır.
  - **Google Haritalar bağlantısı:** uzun adres çubuğu bağlantısından (`!3d..!4d..`, `@lat,lng`, `?q=lat,lng`) ya da
    `41.0, 29.0` metninden konum okunur. Kısa `maps.app.goo.gl` bağlantıları okunamaz (sunucu dış adrese istek atmaz).
- İğne konmadan il + ilçe kaydedilebilir; o zaman uygulama haritada göstermez, mesafe yazmaz.
- **Konumu kaldır:** il/ilçe/adres/iğne silinir, sektör kalır.

Harita karoları `tile.openstreetmap.org`'dan gelir. Bunun için **yalnızca `/mudur` sayfasında** CSP `img-src` bu adrese,
`Permissions-Policy` `geolocation=(self)`'e açılır (`app/main.py`); müşteri sayfaları ve diğer paneller "yurt dışı istek
yok" kuralıyla kalır. Karolar kart görünür olunca yüklenir; OSM'e yalnızca sayfanın kökeni (Referer) gider.
Atıf: haritada "© OpenStreetMap katkıcıları".

## Saklama
`settings`: `location_city`, `location_district`, `location_address`, `location_lat`, `location_lng` (6 ondalık),
`business_sector`. **`address` anahtarı kullanılmaz** — eski "Hakkımızda" temizliği (`db.py`) her açılışta onu siler.

## API
| Uç | Yetki | Açıklama |
|---|---|---|
| `GET /api/admin/location` | müdür | `{city, district, address, lat, lng, sector, sectors[]}` |
| `POST /api/admin/location` | müdür | gövde `{city, district, address, lat, lng, sector}`; hepsi birlikte doğrulanır, hata → `status:error` + Türkçe `message`, eski değer korunur. Denetim kaydı `location_updated`. |
| `GET /api/home-data` | herkese açık | `info.location` = `{city, district, address, lat, lng}` ya da `null`; `info.sector` = `"food_coffee" \| "local_shop" \| ""` |
| `GET /api/public-info` | herkese açık, IP başına 60/dk | dizin özeti: `server_url, business_name, accent_color, logo_url (mutlak), stamp_target, reward_name, sector, location, supports_nfc`. Müşteri verisi / KVKK / menü yok, çerez yok. |

Doğrulama: il listede olmalı; ilçe o ile bağlı; `lat`/`lng` ikisi birlikte ve Türkiye kutusunda
(enlem 35.8–42.2, boylam 25.6–44.9).

## Dizin
Merkezi işletme dizini (`kafe-sadakat.github.io/dizin.json`) her işletme sunucusunun `/api/public-info`'sunu okuyup
mobil uygulamanın `DirectoryCafe` biçimine çevirir; ayrıntı o depodaki `tools/build_directory.py`.

## Gizlilik
İşletme konumu kapıdaki adres gibi herkese açıktır. **Müşterinin konumu sunucuya hiç gönderilmez:** "yakınımdaki"
mesafesi mobil uygulamada telefonda hesaplanır.
