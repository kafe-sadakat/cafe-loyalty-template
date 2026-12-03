import * as Notifications from "expo-notifications";
import React, { useState } from "react";
import {
  Alert,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from "react-native";
import { useAuth } from "../context/AuthContext";
import { mobileApi } from "../services/api";
import { formatBirthday, parseBirthdayInput } from "../services/birthdayDate";
import {
  AppearancePreference,
  THEME_COLORS,
  THEME_COLOR_NAMES,
} from "../services/userPrefsStore";
import { onColor } from "../theme/colors";
import { useAppTheme } from "../theme/ThemeContext";

export const ProfileScreen: React.FC = () => {
  const { user, updateUserLocal, signOut, deleteAccountPermanently } = useAuth();
  const { prefs, theme, setAppearance, setThemeColor } = useAppTheme();
  const [fullName, setFullName] = useState(user?.full_name || "");
  const [marketing, setMarketing] = useState(Boolean(user?.marketing_consent));
  const [birthdayText, setBirthdayText] = useState(formatBirthday(user?.birth_date));
  const [birthdaySaving, setBirthdaySaving] = useState(false);
  const [saving, setSaving] = useState(false);
  const [exportJson, setExportJson] = useState<string | null>(null);

  if (!user) return null;

  const handleSaveProfile = async () => {
    setSaving(true);
    try {
      const res = await mobileApi.updateProfile({
        full_name: fullName,
        marketing_consent: marketing,
      });
      await updateUserLocal(res.user);
      Alert.alert("Başarılı", "Profil ve izin tercihleriniz güncellendi.");
    } catch (err) {
      Alert.alert("Hata", err instanceof Error ? err.message : "Güncellenemedi.");
    } finally {
      setSaving(false);
    }
  };

  const handleSaveBirthday = () => {
    if (user.birth_date || birthdaySaving) return;
    let birthDate: string;
    try {
      birthDate = parseBirthdayInput(birthdayText);
    } catch (err) {
      Alert.alert("Doğum Tarihi", err instanceof Error ? err.message : "Geçerli bir tarih giriniz.");
      return;
    }

    Alert.alert(
      "Doğum tarihini kaydet",
      "Bu tarih bir daha değiştirilemez. Doğru olduğundan emin misiniz?",
      [
        { text: "Vazgeç", style: "cancel" },
        {
          text: "Onayla",
          onPress: async () => {
            setBirthdaySaving(true);
            try {
              const response = await mobileApi.setBirthday(birthDate);
              await updateUserLocal(response.user);
              setBirthdayText(formatBirthday(response.user.birth_date));
              Alert.alert("Kaydedildi", response.message);
            } catch (err) {
              Alert.alert("Doğum Tarihi", err instanceof Error ? err.message : "Tarih kaydedilemedi.");
            } finally {
              setBirthdaySaving(false);
            }
          },
        },
      ]
    );
  };

  const changeAppearance = async (appearance: AppearancePreference) => {
    try {
      await setAppearance(appearance);
    } catch (err) {
      Alert.alert("Görünüm", err instanceof Error ? err.message : "Tercih kaydedilemedi.");
    }
  };

  const changeThemeColor = async (color: (typeof THEME_COLORS)[number]) => {
    try {
      await setThemeColor(color);
    } catch (err) {
      Alert.alert("Görünüm", err instanceof Error ? err.message : "Renk tercihi kaydedilemedi.");
    }
  };

  const handleEnablePush = async () => {
    try {
      const perm = await Notifications.requestPermissionsAsync();
      if (perm.status !== "granted") {
        Alert.alert("Bildirim İzni", "Cihaz ayarlarından bildirim iznini açabilirsiniz.");
        return;
      }
      const tok = await Notifications.getExpoPushTokenAsync();
      await mobileApi.registerPushToken(
        tok.data,
        Platform.OS === "android" ? "android" : "ios"
      );
      Alert.alert("Bildirimler Aktif", "Damga ve ödül bildirimleri cihazınıza iletilecek.");
    } catch (err) {
      Alert.alert("Bildirim", err instanceof Error ? err.message : "Bildirim kaydı yapılamadı.");
    }
  };

  const handleExportData = async () => {
    try {
      const data = await mobileApi.exportMyData();
      setExportJson(JSON.stringify(data, null, 2));
    } catch (err) {
      Alert.alert("Hata", err instanceof Error ? err.message : "Veri kopyası alınamadı.");
    }
  };

  const confirmDeleteAccount = () => {
    Alert.alert(
      "Hesabımı ve Verilerimi Sil",
      "Bu işlem geri alınamaz. Üye olduğunuz tüm kafelerdeki kişisel verileriniz, aktif damgalarınız ve kazanılmış ödül biletleriniz kalıcı olarak silinecektir. Onaylıyor musunuz?",
      [
        { text: "Vazgeç", style: "cancel" },
        {
          text: "Evet, Kalıcı Olarak Sil",
          style: "destructive",
          onPress: async () => {
            try {
              await deleteAccountPermanently();
              Alert.alert("Hesap Silindi", "Hesabınız ve tüm kişisel verileriniz silindi.");
            } catch (err) {
              Alert.alert("Hata", err instanceof Error ? err.message : "Hesap silinemedi.");
            }
          },
        },
      ]
    );
  };

  return (
    <ScrollView
      style={[styles.screen, { backgroundColor: theme.colors.background }]}
      contentContainerStyle={styles.content}
    >
      <View style={[styles.card, { backgroundColor: theme.colors.surface, borderColor: theme.colors.border }]}>
        <Text style={[styles.sectionTitle, { color: theme.colors.text }]}>Görünüm</Text>
        <Text style={[styles.label, { color: theme.colors.muted }]}>Görünüm Modu</Text>
        <View style={styles.appearanceRow} accessibilityRole="radiogroup">
          {(
            [
              ["system", "Sistem"],
              ["light", "Açık"],
              ["dark", "Koyu"],
            ] as const
          ).map(([value, label]) => {
            const selected = prefs.appearance === value;
            return (
              <Pressable
                key={value}
                accessibilityRole="radio"
                accessibilityState={{ selected }}
                onPress={() => changeAppearance(value)}
                style={[
                  styles.appearanceOption,
                  {
                    backgroundColor: selected ? theme.colors.brand : theme.colors.elevated,
                    borderColor: selected ? theme.colors.brand : theme.colors.border,
                  },
                ]}
              >
                <Text style={{ color: selected ? theme.colors.onBrand : theme.colors.text, fontWeight: "600" }}>
                  {label}
                </Text>
              </Pressable>
            );
          })}
        </View>
        <Text style={[styles.label, { color: theme.colors.muted }]}>Tema Rengi</Text>
        <View style={styles.paletteRow}>
          {THEME_COLORS.map((color) => {
            const selected = prefs.themeColor === color;
            return (
              <Pressable
                key={color}
                accessibilityRole="radio"
                accessibilityLabel={`Tema rengi ${THEME_COLOR_NAMES[color]}`}
                accessibilityState={{ selected }}
                onPress={() => changeThemeColor(color)}
                style={styles.colorHitTarget}
              >
                <View
                  style={[
                    styles.colorSwatch,
                    { backgroundColor: color, borderColor: selected ? theme.colors.text : "transparent" },
                  ]}
                >
                  {selected && <Text style={{ color: onColor(color), fontSize: 20, fontWeight: "700" }}>✓</Text>}
                </View>
              </Pressable>
            );
          })}
        </View>
      </View>

      <View style={[styles.card, { backgroundColor: theme.colors.surface, borderColor: theme.colors.border }]}>
        <Text style={[styles.sectionTitle, { color: theme.colors.text }]}>Hesap Bilgileri</Text>
        <Text style={[styles.label, { color: theme.colors.muted }]}>Ad Soyad</Text>
        <TextInput
          style={[styles.input, { backgroundColor: theme.colors.field, borderColor: theme.colors.border, color: theme.colors.text }]}
          value={fullName}
          onChangeText={setFullName}
          maxLength={40}
        />

        {!!user.phone_formatted && (
          <Text style={[styles.metaText, { color: theme.colors.muted }]}>Telefon: {user.phone_formatted}</Text>
        )}
        {!!user.email && <Text style={[styles.metaText, { color: theme.colors.muted }]}>E-posta: {user.email}</Text>}

        <View style={styles.birthdaySection}>
          <Text style={[styles.label, { color: theme.colors.muted }]}>Doğum Tarihi</Text>
          {user.birth_date ? (
            <View style={[styles.birthdayLocked, { backgroundColor: theme.colors.elevated, borderColor: theme.colors.border }]}>
              <Text style={[styles.birthdayValue, { color: theme.colors.text }]}>🔒 {formatBirthday(user.birth_date)}</Text>
              <Text style={[styles.switchDesc, { color: theme.colors.muted }]}>
                Bu tarih bir daha değiştirilemez.
              </Text>
            </View>
          ) : (
            <>
              <TextInput
                style={[styles.input, { backgroundColor: theme.colors.field, borderColor: theme.colors.border, color: theme.colors.text }]}
                value={birthdayText}
                onChangeText={setBirthdayText}
                placeholder="GG.AA.YYYY"
                placeholderTextColor={theme.colors.muted}
                keyboardType="number-pad"
                maxLength={10}
                accessibilityLabel="Doğum tarihi, gün ay yıl"
              />
              <Pressable
                style={[styles.birthdayBtn, { backgroundColor: theme.colors.brand }]}
                onPress={handleSaveBirthday}
                disabled={birthdaySaving}
              >
                <Text style={[styles.saveBtnText, { color: theme.colors.onBrand }]}>
                  {birthdaySaving ? "Kaydediliyor..." : "Doğum Tarihini Kaydet"}
                </Text>
              </Pressable>
            </>
          )}
        </View>

        <View style={styles.switchRow}>
          <View style={{ flex: 1, paddingRight: 10 }}>
            <Text style={[styles.switchTitle, { color: theme.colors.text }]}>Kampanya ve Fırsat Bildirimleri</Text>
            <Text style={[styles.switchDesc, { color: theme.colors.muted }]}>
              Ticari elektronik ileti ve açık rıza onayınızı dilediğiniz an geri alabilirsiniz.
            </Text>
          </View>
          <Switch
            value={marketing}
            onValueChange={setMarketing}
            trackColor={{ true: theme.colors.brand, false: theme.colors.border }}
          />
        </View>

        <Pressable style={[styles.saveBtn, { backgroundColor: theme.colors.brand }]} onPress={handleSaveProfile} disabled={saving}>
          <Text style={[styles.saveBtnText, { color: theme.colors.onBrand }]}>{saving ? "Kaydediliyor..." : "Değişiklikleri Kaydet"}</Text>
        </Pressable>
      </View>

      <View style={[styles.card, { backgroundColor: theme.colors.surface, borderColor: theme.colors.border }]}>
        <Text style={[styles.sectionTitle, { color: theme.colors.text }]}>Cihaz & KVKK Hakları</Text>
        <Pressable style={styles.actionRow} onPress={handleEnablePush}>
          <Text style={[styles.actionText, { color: theme.colors.text }]}>🔔 Cihaz Bildirimlerini Etkinleştir</Text>
        </Pressable>
        <Pressable style={styles.actionRow} onPress={handleExportData}>
          <Text style={[styles.actionText, { color: theme.colors.text }]}>📄 Kişisel Verilerimin Kopyasını Görüntüle (KVKK m.11)</Text>
        </Pressable>
        <Pressable style={styles.actionRow} onPress={signOut}>
          <Text style={[styles.actionText, { color: theme.colors.text }]}>🚪 Oturumu Kapat</Text>
        </Pressable>
      </View>

      {/* Apple App Store Guideline 5.1.1(v) & Google Play Data Safety Zorunlu Hesap Silme Alanı */}
      <View style={styles.dangerCard}>
        <Text style={styles.dangerTitle}>Tehlikeli Bölge</Text>
        <Text style={styles.dangerDesc}>
          Hesabınızı sildiğinizde tüm kafelerdeki üyelikleriniz, damgalarınız ve kişisel verileriniz anında silinir.
        </Text>
        <Pressable style={styles.deleteBtn} onPress={confirmDeleteAccount}>
          <Text style={styles.deleteBtnText}>Hesabımı ve Verilerimi Kalıcı Olarak Sil</Text>
        </Pressable>
      </View>

      <Modal visible={exportJson !== null} animationType="slide" presentationStyle="pageSheet">
        <View style={[styles.modalWrap, { backgroundColor: theme.colors.background }]}>
          <View
            style={[
              styles.modalHeader,
              { backgroundColor: theme.colors.surface, borderBottomColor: theme.colors.border },
            ]}
          >
            <Text style={[styles.sectionTitle, { color: theme.colors.text }]}>KVKK Veri Dökümü (JSON)</Text>
            <Pressable onPress={() => setExportJson(null)}>
              <Text style={[styles.closeText, { color: theme.colors.brand }]}>Kapat</Text>
            </Pressable>
          </View>
          <ScrollView style={{ padding: 16 }}>
            <Text style={[styles.mono, { color: theme.colors.text }]}>{exportJson}</Text>
          </ScrollView>
        </View>
      </Modal>
    </ScrollView>
  );
};

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: "#FAF9F7" },
  content: { padding: 16, paddingBottom: 40 },
  card: {
    backgroundColor: "#FFFFFF",
    borderRadius: 16,
    padding: 16,
    marginBottom: 16,
    borderWidth: 1,
    borderColor: "#E5E7EB",
  },
  appearanceRow: { flexDirection: "row", gap: 8, marginBottom: 16 },
  appearanceOption: {
    flex: 1,
    minHeight: 44,
    alignItems: "center",
    justifyContent: "center",
    borderRadius: 12,
    borderWidth: 1,
    paddingHorizontal: 4,
  },
  paletteRow: { flexDirection: "row", flexWrap: "wrap", marginBottom: 4 },
  colorHitTarget: {
    width: 44,
    height: 44,
    alignItems: "center",
    justifyContent: "center",
  },
  colorSwatch: {
    width: 34,
    height: 34,
    borderRadius: 17,
    borderWidth: 2,
    alignItems: "center",
    justifyContent: "center",
  },
  birthdaySection: { marginTop: 12 },
  birthdayLocked: {
    paddingHorizontal: 12,
    paddingVertical: 11,
    borderWidth: 1,
    borderRadius: 10,
  },
  birthdayValue: { fontSize: 15, fontWeight: "600", marginBottom: 4 },
  birthdayBtn: {
    borderRadius: 10,
    minHeight: 44,
    paddingVertical: 12,
    alignItems: "center",
    justifyContent: "center",
    marginBottom: 10,
  },
  sectionTitle: { fontSize: 17, fontWeight: "700", color: "#111827", marginBottom: 12 },
  label: { fontSize: 13, fontWeight: "600", color: "#374151", marginBottom: 6 },
  input: {
    backgroundColor: "#F9FAFB",
    borderWidth: 1,
    borderColor: "#D1D5DB",
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 11,
    fontSize: 15,
    marginBottom: 10,
  },
  metaText: { fontSize: 13, color: "#6B7280", marginBottom: 6 },
  switchRow: { flexDirection: "row", alignItems: "center", marginVertical: 12 },
  switchTitle: { fontSize: 14, fontWeight: "600", color: "#111827" },
  switchDesc: { fontSize: 12, color: "#6B7280", marginTop: 2 },
  saveBtn: {
    backgroundColor: "#1E4D3F",
    borderRadius: 10,
    paddingVertical: 13,
    alignItems: "center",
    marginTop: 6,
  },
  saveBtnText: { color: "#FFFFFF", fontWeight: "700", fontSize: 15 },
  actionRow: {
    paddingVertical: 13,
    borderBottomWidth: 1,
    borderBottomColor: "#F3F4F6",
  },
  actionText: { fontSize: 15, color: "#1F2937", fontWeight: "500" },
  dangerCard: {
    backgroundColor: "#FEF2F2",
    borderRadius: 16,
    padding: 16,
    borderWidth: 1,
    borderColor: "#FECACA",
  },
  dangerTitle: { fontSize: 16, fontWeight: "700", color: "#991B1B", marginBottom: 4 },
  dangerDesc: { fontSize: 13, color: "#7F1D1D", lineHeight: 19, marginBottom: 12 },
  deleteBtn: {
    backgroundColor: "#DC2626",
    borderRadius: 10,
    paddingVertical: 13,
    alignItems: "center",
  },
  deleteBtnText: { color: "#FFFFFF", fontWeight: "700", fontSize: 14 },
  modalWrap: { flex: 1, backgroundColor: "#FAF9F7" },
  modalHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    padding: 16,
    backgroundColor: "#FFFFFF",
    borderBottomWidth: 1,
    borderBottomColor: "#E5E7EB",
  },
  closeText: { color: "#1E4D3F", fontWeight: "700", fontSize: 15 },
  mono: { fontFamily: Platform.OS === "ios" ? "Menlo" : "monospace", fontSize: 12, color: "#111827" },
});
