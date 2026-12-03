# Plan özellikleri (PLAN_FEATURES)

Mührüm abonelik hizmetinde her işletme bir plana abonedir; planda olmayan özellikler işletme sunucusunda kapatılır.
Kendi sunucusunu kuran işletme için hiçbir şey değişmez: değişken yoksa ya da `all` ise her özellik açıktır.

| Değer | Anlamı |
|---|---|
| `all` (varsayılan) | Her özellik açık |
| `none` | Başlangıç planı: aşağıdaki dört özellik kapalı |
| `nfc,push,student,reports` | Virgülle açık özellikler (Profesyonel planı hepsi) |

Bilinmeyen ad varsa uygulama açılmaz (`validate_plan_features`).

| Özellik | Kapalıyken |
|---|---|
| `nfc` | NTAG 424 DNA dokunuşu damga vermez (`nfc_unavailable`, müşteri QR'a yönlendirilir); `POST /api/admin/nfc-tags/*` ve NFC anahtarı kaydetme 403 |
| `push` | `/api/admin/push/preview`, `/push/send`, `/push/test` 403 (otomatik bildirimler etkilenmez) |
| `student` | `/api/me/student-verification` (GET/POST) ve `/api/admin/student-verifications*` 403 |
| `reports` | `/api/admin/reports/months`, `/reports/monthly-export` 403 |

- 403 gövdesi: `{"status": "error", "error": "plan_feature", "feature": "<ad>", "message": "… mevcut planınızda yok …"}`.
- Müdür paneli: kilitli bölüm DOM'da kalır ama gizlenir, yerine kilit kartı görünür; `PLAN_UPGRADE_URL` doluysa
  "Planı yükselt" bağlantısı (abonelik hesabı). Panel JS'i kapalı özelliğin verisini hiç istemez.
- `/api/home-data` → `plan_features` listesi (mobil uygulama plan dışı bölümleri gizleyebilir).
- Abonelik hizmetinde değeri sunucu hazırlayıcı (`cafe-loyalty-billing/provisioner`) yazar; plan değişince `.env`
  güncellenip konteyner yeniden oluşturulur.

Kod: `app/config.py` (`get_plan_features`, `validate_plan_features`), `app/services/plan_features.py`
(`require_feature`, `PlanFeatureDisabled`, `panel_context`), testler `tests/test_plan_features.py`.
