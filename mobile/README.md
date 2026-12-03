# Kafe Sadakat — Mobil Uygulama (iOS App Store & Google Play Store)

React Native + Expo + TypeScript ile geliştirilmiş, **Apple App Store** ve **Google Play Store** inceleme kurallarına tam uyumlu yerel mobil uygulama.

## Mağaza Uyumluluk Kontrolleri

- **Guideline 4.2 (Minimum İşlevsellik):** WebView sarmalayıcı değildir; tamamen yerel (native) React Native bileşenleri, yerel kamera barkod okuyucusu (`expo-camera`), titreşim geri bildirimi (`expo-haptics`), `SecureStore` şifreli oturum saklama ve `AsyncStorage` çevrimdışı cüzdan önbelleği içerir.
- **Guideline 5.1.1(v) (Uygulama İçi Hesap Silme):** `Profil > Hesabımı ve Verilerimi Kalıcı Olarak Sil` adımı üzerinden tüm bağlı kafelerdeki kişisel verileri ve merkezi hesabı anında siler (`DELETE /api/v1/mobile/account`).
- **Guideline 2.1 / 5.1.1 (Üyeliksiz Ön İnceleme):** Giriş ekranında *"Üye Olmadan Anlaşmalı Kafeleri ve Menüleri İncele"* modu bulunur; kullanıcılar kayıt olmadan kafeleri ve menüleri görebilir.
- **Guideline 4.8 (Sign in with Apple):** iOS cihazlarda yerel `AppleAuthenticationButton` ile telefon numarası zorlamadan giriş desteklenir (`POST /api/v1/mobile/auth/apple`).
- **Guideline 3.1.1 / 3.1.3(b) (Ödeme & Abonelik):** Kafe abonelik tahsilatları B2B web panelinden (`/api/saas/*`) yürütülür; mobil uygulama içinde son kullanıcıya harici ödeme bağlantısı sunulmaz.

## Geliştirme ve Derleme

```bash
cd mobile
npm install --legacy-peer-deps
npm run typecheck
npx expo start
```

### Mağaza Çıktıları (EAS Build)

1. `app.json` içindeki `extra.apiBaseUrl` değerini canlı sunucu adresinizle güncelleyin.
2. iOS (`.ipa` — App Store / TestFlight) ve Android (`.aab` — Google Play Console) derlemesi:
   ```bash
   npx eas-cli build --platform all --profile production
   ```
