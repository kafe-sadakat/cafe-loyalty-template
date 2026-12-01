# Google / Apple ile giriş

Müşteri telefon numarası yazmadan, Google ya da Apple hesabıyla kayıt olur ve girer. SMS gönderilmez; e-posta adresini
ve hesabı sağlayıcı (Google / Apple) doğrulamıştır. Telefonla giriş (`/api/auth/login`, web kartı) aynen çalışmaya devam
eder; ikisi aynı veritabanında yan yana durur.

Kod: `app/services/social_auth.py` (belirteç doğrulama), `loyalty.get_or_create_social_customer` / `login_with_social`,
uç `POST /api/auth/social` (`app/routes/api.py`). Testler: `tests/test_social_login.py`.

## 1. Sunucu ayarı (.env)

| Değişken | Değer |
|---|---|
| `GOOGLE_CLIENT_IDS` | Google Cloud'daki **Web uygulaması** türü OAuth istemci kimliği (`…apps.googleusercontent.com`). Mobil uygulamanın `GOOGLE_WEB_CLIENT_ID`'si ile aynı değer. Birden fazlaysa virgülle. |
| `APPLE_CLIENT_IDS` | iOS paket kimliği (ör. `app.muhrum.mobile`). Web için Services ID eklenebilir. |
| `SOCIAL_NONCE_REQUIRED` | `1` (varsayılan): belirteç bu sunucunun verdiği tek kullanımlık `nonce`u taşımalı (§4a). `0` yalnız nonce desteklemeyen eski istemci için geçici kaçış yoludur. |

Boş bırakılan sağlayıcı kapalıdır: `GET /api/home-data` yanıtındaki `auth_providers` listesinde yer almaz, uygulama o
düğmeyi göstermez. Bu değerler gizli değildir (uygulamanın içinde de bulunur) ama kuruluma özeldir; şablonda varsayılan yoktur.

Sunucu, sağlayıcının açık anahtarlarını ilk girişte indirir ve 1 saat önbellekte tutar:
`https://www.googleapis.com/oauth2/v3/certs`, `https://appleid.apple.com/auth/keys` (giden HTTPS erişimi gerekir).

## 2. Google Cloud kurulumu (bir kez, uygulama sahibi yapar)

1. <https://console.cloud.google.com> → yeni proje (ör. "Mührüm").
2. **API'ler ve Hizmetler → OAuth izin ekranı**: Harici; uygulama adı, destek e-postası, gizlilik politikası adresi.
   Yalnız `openid`, `email`, `profile` kullanıldığı için Google incelemesi gerekmez; durumu **Üretimde** yapın.
3. **Kimlik Bilgileri → OAuth istemci kimliği oluştur → Web uygulaması**. Çıkan kimlik:
   sunucuda `GOOGLE_CLIENT_IDS`, mobilde `GOOGLE_WEB_CLIENT_ID`.
4. **Android** türünde istemci kimliği: paket adı `app.muhrum.mobile` + imza sertifikasının **SHA-1** parmak izi.
   Her imza için ayrı bir Android istemcisi gerekir:
   - Play App Signing anahtarı (Play Console → Uygulama bütünlüğü → Uygulama imzalama) — mağazadan inen uygulama;
   - yükleme anahtarı (`keytool -list -v -keystore puv-upload.jks -alias puv-upload`) — elle kurulan imzalı APK;
   - geliştirme derlemesi için hata ayıklama anahtarı.
   Bu kimlik uygulamaya yazılmaz; Google, paket adı + SHA-1 eşleşmesine bakar. Eşleşmezse giriş `DEVELOPER_ERROR` verir.
5. **iOS** türünde istemci kimliği (iPhone sürümü için): paket kimliği `app.muhrum.mobile`. Mobilde `GOOGLE_IOS_CLIENT_ID`
   ve tersine çevrilmiş hâli `GOOGLE_IOS_URL_SCHEME` (`com.googleusercontent.apps.…`).

## 3. Apple kurulumu (iPhone sürümü için)

Apple Developer Program üyeliği gerekir. App Store, Google ile girişi olan uygulamada Apple ile girişi de zorunlu tutar.
App ID'de **Sign In with Apple** yeteneği açılır (EAS derlemesi `ios.usesAppleSignIn` ile bunu yönetir). Sunucuda
`APPLE_CLIENT_IDS=app.muhrum.mobile`. Apple ile giriş yalnız iPhone'da sunulur; Android'de Google düğmesi vardır.

## 4. API

Önce `POST /api/auth/social/nonce` (gövdesiz) → `{"status": "success", "nonce": "<43 karakter>", "expires_in": 600}`.
Uygulama bu değeri Google'a verir (Android Credential Manager `setNonce`); Google onu imzalı belirtecin `nonce`
alanına koyar. Sonra:

`POST /api/auth/social`

```json
{ "provider": "google", "id_token": "<nonce'lu ID token>", "full_name": "Ayşe Yılmaz",
  "kvkk_read": true, "marketing_consent": false, "device_token": "<varsa>" }
```

Yanıt `/api/auth/login` ile aynıdır, ek olarak `email` ve `auth_provider`:

- `success` + `device_token` (+ `welcome_gift` / `welcome_message` …): cihaz bağlandı.
- `consent_required`: yeni hesap için Aydınlatma Metni teyidi gerekir (`kvkk_read: true` ile yeniden gönderin).
- `error` + `message`: belirteç geçersiz / süresi dolmuş / yöntem kapalı / e-posta doğrulanmamış / ad-soyad gerekli
  (`registration_requires_name` açıkken) / e-posta alınamadı / aynı IP'den çok fazla yeni kayıt.
- `error` + `code: "nonce_invalid"`: belirteçte nonce yok, nonce bu sunucunun değil, 10 dakikası dolmuş ya da daha önce
  kullanılmış. Uygulama yeni nonce alıp girişi baştan yapar (kullanıcı Google ekranını tekrar görmez).

### 4a. Nonce — belirtecin başka sunucuda ya da ikinci kez kullanılmaması

Tüm işletme sunucuları aynı Google Cloud istemcisini (aynı `aud`) kabul eder. Nonce olmadan bir sunucuya gönderilen
belirteç (ör. kötü niyetli bir işletmecinin elinde) süresi dolana kadar (~1 saat) başka bir işletme sunucusunda da
kullanılabilirdi. Artık her giriş, o sunucunun az önce verdiği nonce'u taşımak zorundadır: sunucu nonce'un yalnızca
SHA-256 özetini `social_nonces` tablosunda tutar, 10 dakika geçerli sayar ve kabul edince tüketir. Başka sunucunun
verdiği nonce bu sunucuda kayıtlı değildir; aynı belirteç ikinci kez gelirse nonce zaten kullanılmıştır.

Eşleştirme sırası: (1) bu Google/Apple hesabının bağlı olduğu müşteri; (2) yoksa sağlayıcının doğruladığı **aynı
e-postalı** müşteri — hesap ona bağlanır (önce Google, sonra Apple ile giren aynı kişi tek hesapta toplanır); (3) yoksa
yeni müşteri (`phone_e164` boş, `email` dolu). Kayıt hediyesi, hediye kilitleri ve seri kayıt sınırı telefonla kayıttaki
gibidir. Apple adı yalnız ilk girişte uygulamaya verir; uygulama saklar ve `full_name` olarak yollar.

## 5. KVKK

- **Silme / indirme** (`/api/delete-my-data`, `/api/me/export`): telefonsuz hesapta teyit `email` alanıyla yapılır
  (`{"email": "...", "device_token": "..."}`); telefonla kayıtlı hesapta eskisi gibi `phone`.
- Silmede e-posta ve Google/Apple bağları silinir; hesabın anahtarlı özeti (`deleted_customers_registry`,
  `key_type='social'`) saklanır — aynı hesap geri dönünce yeni hesap açılır ama kayıt hediyesi verilmez.
- Veri kopyasında `profile.email` ve `sign_in_methods` (sağlayıcı + tarihler; hesap kimliği verilmez) bulunur.

## 6. Güvenlik notları

- İmza yalnız **RS256** ve sağlayıcının `kid` ile seçilen anahtarıyla doğrulanır; `iss`, `aud`, `exp`, `iat` (60 sn
  kayma payı) ve `sub` zorunludur. Doğrulanmamış e-postalı belirteç reddedilir. Belirteç ve e-posta günlüğe yazılmaz.
- Belirteç tek kullanımlıktır ve yalnız nonce'u veren sunucuda geçer (§4a). Mobil uygulama Google girişini Android
  Credential Manager ile yapar (`modules/puv-google-id`); eski `@react-native-google-signin` kütüphanesinin ücretsiz
  sürümü nonce desteklemediği için kaldırıldı.
- Giriş ucu IP başına dakikada 20 istekle sınırlıdır; yeni hesap açma, telefonla kayıttaki IP sınırını paylaşır.

## 7. Paneller

Müdür listesinde telefonsuz müşterinin e-postası görünür ve e-postayla aranabilir; kasa araması `@` içeren sorguyu
e-posta başlangıcı olarak arar ve e-postayı maskeli gösterir (`ay***@example.com`). Kasada telefonla kayıt aynen durur.
