import * as AppleAuthentication from "expo-apple-authentication";
import * as Device from "expo-device";
import React, { useEffect, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { useAuth } from "../context/AuthContext";
import { mobileApi } from "../services/api";
import { LegalResponse } from "../types/api";
import { useAppTheme } from "../theme/ThemeContext";

export const AuthScreen: React.FC = () => {
  const { completeAuth, setGuestMode } = useAuth();
  const { theme } = useAppTheme();
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [fullName, setFullName] = useState("");
  const [step, setStep] = useState<"phone" | "otp">("phone");
  const [isExistingUser, setIsExistingUser] = useState(true);
  const [kvkkRead, setKvkkRead] = useState(false);
  const [marketingConsent, setMarketingConsent] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [legal, setLegal] = useState<LegalResponse | null>(null);
  const [legalModal, setLegalModal] = useState<"kvkk" | "marketing" | null>(null);
  const [appleAvailable, setAppleAvailable] = useState(false);

  useEffect(() => {
    mobileApi.getLegal().then(setLegal).catch(() => null);
    if (Platform.OS === "ios") {
      AppleAuthentication.isAvailableAsync()
        .then(setAppleAvailable)
        .catch(() => setAppleAvailable(false));
    }
  }, []);

  const handleRequestOtp = async () => {
    setSubmitting(true);
    try {
      const res = (await mobileApi.requestOtp(phone)) as {
        is_registered: boolean;
        dev_otp_code?: string;
      };
      setIsExistingUser(res.is_registered);
      if (res.dev_otp_code) {
        setCode(res.dev_otp_code);
      }
      setStep("otp");
    } catch (err) {
      Alert.alert("Uyarı", err instanceof Error ? err.message : "Kod gönderilemedi.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleVerifyOtp = async () => {
    if (!isExistingUser && !kvkkRead) {
      Alert.alert("Aydınlatma Metni", "Devam etmek için KVKK Aydınlatma Metni'ni okuduğunuzu onaylayınız.");
      return;
    }
    setSubmitting(true);
    try {
      const res = await mobileApi.verifyOtp({
        phone,
        code,
        full_name: isExistingUser ? undefined : fullName,
        kvkk_read: isExistingUser ? true : kvkkRead,
        marketing_consent: marketingConsent,
        platform: Platform.OS === "android" ? "android" : "ios",
        device_name: Device.modelName || Platform.OS,
      });
      await completeAuth(res.user, res.access_token, res.refresh_token);
    } catch (err) {
      Alert.alert("Doğrulama Hatası", err instanceof Error ? err.message : "Giriş yapılamadı.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleAppleSignIn = async () => {
    try {
      const cred = await AppleAuthentication.signInAsync({
        requestedScopes: [
          AppleAuthentication.AppleAuthenticationScope.FULL_NAME,
          AppleAuthentication.AppleAuthenticationScope.EMAIL,
        ],
      });
      const composedName = [cred.fullName?.givenName, cred.fullName?.familyName]
        .filter(Boolean)
        .join(" ")
        .trim();

      setSubmitting(true);
      const res = await mobileApi.signInWithApple({
        apple_sub: cred.user,
        identity_token: cred.identityToken,
        full_name: composedName || undefined,
        email: cred.email,
        kvkk_read: true,
        marketing_consent: marketingConsent,
        platform: "ios",
        device_name: Device.modelName || "iPhone",
      });
      await completeAuth(res.user, res.access_token, res.refresh_token);
    } catch (err: unknown) {
      const e = err as { code?: string; message?: string };
      if (e?.code !== "ERR_REQUEST_CANCELED") {
        Alert.alert("Apple ile Giriş", e?.message || "Giriş tamamlanamadı.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <ScrollView
      contentContainerStyle={[styles.container, { backgroundColor: theme.colors.background }]}
      keyboardShouldPersistTaps="handled"
    >
      <View style={styles.brandHeader}>
        <View style={[styles.logoCircle, { backgroundColor: theme.colors.brand }]}>
          <Text style={styles.logoEmoji}>☕</Text>
        </View>
        <Text style={[styles.title, { color: theme.colors.text }]}>Kafe Sadakat</Text>
        <Text style={[styles.subtitle, { color: theme.colors.muted }]}>
          Favori kafelerindeki tüm dijital damga kartların ve ücretsiz kahve ödüllerin tek cüzdanda.
        </Text>
      </View>

      <View style={[styles.card, { backgroundColor: theme.colors.surface, borderColor: theme.colors.border }]}>
        {step === "phone" ? (
          <>
            <Text style={[styles.label, { color: theme.colors.text }]}>Cep Telefonu Numaranız</Text>
            <TextInput
              style={[styles.input, { backgroundColor: theme.colors.field, borderColor: theme.colors.border, color: theme.colors.text }]}
              placeholderTextColor={theme.colors.muted}
              placeholder="5XX XXX XX XX"
              keyboardType="phone-pad"
              value={phone}
              onChangeText={setPhone}
              maxLength={15}
            />
            <Pressable
              style={[styles.primaryBtn, { backgroundColor: theme.colors.brand }, submitting && styles.disabledBtn]}
              onPress={handleRequestOtp}
              disabled={submitting || phone.trim().length < 10}
            >
              {submitting ? (
                <ActivityIndicator color={theme.colors.onBrand} />
              ) : (
                <Text style={[styles.primaryBtnText, { color: theme.colors.onBrand }]}>Doğrulama Kodu Gönder</Text>
              )}
            </Pressable>

            {appleAvailable && (
              <View style={styles.appleContainer}>
                <AppleAuthentication.AppleAuthenticationButton
                  buttonType={AppleAuthentication.AppleAuthenticationButtonType.SIGN_IN}
                  buttonStyle={AppleAuthentication.AppleAuthenticationButtonStyle.BLACK}
                  cornerRadius={12}
                  style={styles.appleButton}
                  onPress={handleAppleSignIn}
                />
              </View>
            )}
          </>
        ) : (
          <>
            <Text style={[styles.label, { color: theme.colors.text }]}>6 Haneli Doğrulama Kodu</Text>
            <TextInput
              style={[styles.input, { backgroundColor: theme.colors.field, borderColor: theme.colors.border, color: theme.colors.text }]}
              placeholderTextColor={theme.colors.muted}
              placeholder="123456"
              keyboardType="number-pad"
              value={code}
              onChangeText={setCode}
              maxLength={6}
            />

            {!isExistingUser && (
              <>
                <Text style={[styles.label, { color: theme.colors.text }]}>Adınız ve Soyadınız</Text>
                <TextInput
                  style={[styles.input, { backgroundColor: theme.colors.field, borderColor: theme.colors.border, color: theme.colors.text }]}
                  placeholderTextColor={theme.colors.muted}
                  placeholder="Örn: Ayşe Yılmaz"
                  value={fullName}
                  onChangeText={setFullName}
                  maxLength={40}
                />

                <Pressable style={styles.checkRow} onPress={() => setKvkkRead(!kvkkRead)}>
                  <View
                    style={[
                      styles.checkbox,
                      { borderColor: theme.colors.muted },
                      kvkkRead && { backgroundColor: theme.colors.brand, borderColor: theme.colors.brand },
                    ]}
                  >
                    {kvkkRead && <Text style={styles.checkMark}>✓</Text>}
                  </View>
                  <Text style={[styles.checkText, { color: theme.colors.text }]}>
                    <Text style={[styles.linkText, { color: theme.colors.brand }]} onPress={() => setLegalModal("kvkk")}>
                      KVKK Aydınlatma Metni
                    </Text>
                    {"'ni okudum ve anladım. (Zorunlu)"}
                  </Text>
                </Pressable>

                <Pressable
                  style={styles.checkRow}
                  onPress={() => setMarketingConsent(!marketingConsent)}
                >
                  <View
                    style={[
                      styles.checkbox,
                      { borderColor: theme.colors.muted },
                      marketingConsent && { backgroundColor: theme.colors.brand, borderColor: theme.colors.brand },
                    ]}
                  >
                    {marketingConsent && <Text style={styles.checkMark}>✓</Text>}
                  </View>
                  <Text style={[styles.checkText, { color: theme.colors.text }]}>
                    <Text style={[styles.linkText, { color: theme.colors.brand }]} onPress={() => setLegalModal("marketing")}>
                      Kampanya ve Ticari İleti Onayı
                    </Text>
                    {" veriyorum. (İsteğe Bağlı)"}
                  </Text>
                </Pressable>
              </>
            )}

            <Pressable
              style={[styles.primaryBtn, { backgroundColor: theme.colors.brand }, submitting && styles.disabledBtn]}
              onPress={handleVerifyOtp}
              disabled={submitting || code.trim().length !== 6}
            >
              {submitting ? (
                <ActivityIndicator color={theme.colors.onBrand} />
              ) : (
                <Text style={[styles.primaryBtnText, { color: theme.colors.onBrand }]}>Giriş Yap ve Cüzdanı Aç</Text>
              )}
            </Pressable>

            <Pressable style={styles.secondaryBtn} onPress={() => setStep("phone")}>
              <Text style={[styles.secondaryBtnText, { color: theme.colors.muted }]}>Numarayı Değiştir</Text>
            </Pressable>
          </>
        )}
      </View>

      {/* App Store Guideline 5.1.1(v) / 2.1: Üyeliksiz keşif modu */}
      <Pressable style={styles.guestBtn} onPress={() => setGuestMode(true)}>
        <Text style={[styles.guestBtnText, { color: theme.colors.brand }]}>Üye Olmadan Anlaşmalı Kafeleri ve Menüleri İncele →</Text>
      </Pressable>

      <Modal visible={legalModal !== null} animationType="slide" presentationStyle="pageSheet">
        <View style={[styles.modalContainer, { backgroundColor: theme.colors.background }]}>
          <View
            style={[
              styles.modalHeader,
              { backgroundColor: theme.colors.surface, borderBottomColor: theme.colors.border },
            ]}
          >
            <Text style={[styles.modalTitle, { color: theme.colors.text }]}>
              {legalModal === "kvkk" ? "KVKK Aydınlatma Metni" : "Açık Rıza ve Ticari İleti Metni"}
            </Text>
            <Pressable onPress={() => setLegalModal(null)}>
              <Text style={[styles.closeBtn, { color: theme.colors.brand }]}>Kapat</Text>
            </Pressable>
          </View>
          <ScrollView style={styles.modalBody}>
            <Text style={[styles.legalBodyText, { color: theme.colors.text }]}>
              {legalModal === "kvkk"
                ? legal?.kvkk_disclosure || "Yükleniyor..."
                : legal?.marketing_consent || "Yükleniyor..."}
            </Text>
          </ScrollView>
        </View>
      </Modal>
    </ScrollView>
  );
};

const styles = StyleSheet.create({
  container: {
    flexGrow: 1,
    backgroundColor: "#FAF9F7",
    padding: 24,
    justifyContent: "center",
  },
  brandHeader: {
    alignItems: "center",
    marginBottom: 28,
  },
  logoCircle: {
    width: 68,
    height: 68,
    borderRadius: 34,
    backgroundColor: "#1E4D3F",
    alignItems: "center",
    justifyContent: "center",
    marginBottom: 14,
  },
  logoEmoji: { fontSize: 32 },
  title: {
    fontSize: 28,
    fontWeight: "700",
    color: "#111827",
    marginBottom: 8,
  },
  subtitle: {
    fontSize: 15,
    color: "#4B5563",
    textAlign: "center",
    lineHeight: 22,
  },
  card: {
    backgroundColor: "#FFFFFF",
    borderRadius: 18,
    padding: 20,
    borderWidth: 1,
    borderColor: "#E5E7EB",
  },
  label: {
    fontSize: 14,
    fontWeight: "600",
    color: "#374151",
    marginBottom: 6,
    marginTop: 8,
  },
  input: {
    backgroundColor: "#F9FAFB",
    borderWidth: 1,
    borderColor: "#D1D5DB",
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 13,
    fontSize: 16,
    color: "#111827",
    marginBottom: 12,
  },
  primaryBtn: {
    backgroundColor: "#1E4D3F",
    borderRadius: 12,
    paddingVertical: 15,
    alignItems: "center",
    marginTop: 8,
  },
  disabledBtn: { opacity: 0.6 },
  primaryBtnText: {
    color: "#FFFFFF",
    fontSize: 16,
    fontWeight: "600",
  },
  secondaryBtn: {
    paddingVertical: 12,
    alignItems: "center",
    marginTop: 4,
  },
  secondaryBtnText: {
    color: "#4B5563",
    fontSize: 14,
    fontWeight: "500",
  },
  appleContainer: { marginTop: 14 },
  appleButton: { width: "100%", height: 48 },
  checkRow: {
    flexDirection: "row",
    alignItems: "flex-start",
    marginVertical: 6,
  },
  checkbox: {
    width: 22,
    height: 22,
    borderRadius: 6,
    borderWidth: 1.5,
    borderColor: "#9CA3AF",
    marginRight: 10,
    marginTop: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  checkboxChecked: {
    backgroundColor: "#1E4D3F",
    borderColor: "#1E4D3F",
  },
  checkMark: { color: "#FFFFFF", fontSize: 13, fontWeight: "700" },
  checkText: { flex: 1, fontSize: 13, color: "#374151", lineHeight: 19 },
  linkText: { color: "#1E4D3F", fontWeight: "600", textDecorationLine: "underline" },
  guestBtn: {
    marginTop: 22,
    paddingVertical: 12,
    alignItems: "center",
  },
  guestBtnText: {
    color: "#1E4D3F",
    fontSize: 14,
    fontWeight: "600",
  },
  modalContainer: { flex: 1, backgroundColor: "#FAF9F7" },
  modalHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    padding: 18,
    borderBottomWidth: 1,
    borderBottomColor: "#E5E7EB",
    backgroundColor: "#FFFFFF",
  },
  modalTitle: { fontSize: 17, fontWeight: "700", color: "#111827" },
  closeBtn: { fontSize: 15, fontWeight: "600", color: "#1E4D3F" },
  modalBody: { padding: 18 },
  legalBodyText: { fontSize: 14, color: "#374151", lineHeight: 22, paddingBottom: 40 },
});
