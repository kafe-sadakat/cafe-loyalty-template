import { CameraView, useCameraPermissions } from "expo-camera";
import * as Haptics from "expo-haptics";
import React, { useState } from "react";
import {
  ActivityIndicator,
  Alert,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { mobileApi } from "../services/api";
import { useAppTheme } from "../theme/ThemeContext";

interface Props {
  onSuccessNavigateWallet: () => void;
}

export const ScannerScreen: React.FC<Props> = ({ onSuccessNavigateWallet }) => {
  const { theme } = useAppTheme();
  const [permission, requestPermission] = useCameraPermissions();
  const [scannedLock, setScannedLock] = useState(false);
  const [manualQr, setManualQr] = useState("");
  const [processing, setProcessing] = useState(false);

  const submitQr = async (qrValue: string) => {
    if (processing || !qrValue.trim()) return;
    setScannedLock(true);
    setProcessing(true);
    try {
      const res = await mobileApi.scanQr(qrValue.trim());
      await Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => null);
      Alert.alert(
        res.reward_unlocked ? "🎉 Ücretsiz Kahve Kazandınız!" : "☕ Damga Eklendi!",
        `${res.cafe.name}\n${res.message}\nGüncel Durum: ${res.card.current_stamps}/${res.card.stamp_target}`,
        [{ text: "Cüzdanıma Git", onPress: onSuccessNavigateWallet }]
      );
    } catch (err) {
      await Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(() => null);
      Alert.alert("QR Okutma", err instanceof Error ? err.message : "Geçersiz QR kod.", [
        { text: "Tekrar Dene", onPress: () => setScannedLock(false) },
      ]);
    } finally {
      setProcessing(false);
    }
  };

  if (!permission) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={theme.colors.brand} />
      </View>
    );
  }

  return (
    <View style={[styles.screen, { backgroundColor: theme.dark ? "#111827" : theme.colors.background }]}>
      {permission.granted ? (
        <View style={styles.cameraWrapper}>
          <CameraView
            style={styles.camera}
            facing="back"
            barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
            onBarcodeScanned={
              scannedLock ? undefined : (event) => submitQr(event.data)
            }
          />
          <View style={styles.reticleOverlay} pointerEvents="none">
            <View style={styles.reticleBox} />
            <Text style={styles.reticleHint}>Kasadaki Damga QR kodunu çerçeveye hizalayın</Text>
          </View>
        </View>
      ) : (
        <View style={[styles.permCard, { backgroundColor: theme.colors.surface }]}>
          <Text style={[styles.permTitle, { color: theme.colors.text }]}>Kamera Erişimi Gerekli</Text>
          <Text style={[styles.permDesc, { color: theme.colors.muted }]}>
            Kasadaki sadakat QR kodunu okutarak anında damga kazanmak için kamera izni veriniz.
          </Text>
          <Pressable style={[styles.permBtn, { backgroundColor: theme.colors.brand }]} onPress={requestPermission}>
            <Text style={[styles.permBtnText, { color: theme.colors.onBrand }]}>Kamerayı Etkinleştir</Text>
          </Pressable>
        </View>
      )}

      <View style={[styles.manualCard, { backgroundColor: theme.colors.surface }]}>
        <Text style={[styles.manualLabel, { color: theme.colors.muted }]}>Veya Kasa Bağlantısını / Kodunu Yapıştırın</Text>
        <View style={styles.manualRow}>
          <TextInput
            style={[
              styles.input,
              { backgroundColor: theme.dark ? "#111827" : theme.colors.field, color: theme.colors.text },
            ]}
            placeholderTextColor={theme.colors.muted}
            placeholder="https://.../t/kafe-adi/d/..."
            value={manualQr}
            onChangeText={setManualQr}
            autoCapitalize="none"
          />
          <Pressable
            style={[styles.sendBtn, { backgroundColor: theme.colors.brand }]}
            onPress={() => submitQr(manualQr)}
            disabled={processing}
          >
            <Text style={[styles.sendBtnText, { color: theme.colors.onBrand }]}>{processing ? "..." : "Gönder"}</Text>
          </Pressable>
        </View>
      </View>
    </View>
  );
};

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: "#111827", padding: 16, justifyContent: "space-between" },
  center: { flex: 1, alignItems: "center", justifyContent: "center" },
  cameraWrapper: {
    flex: 1,
    borderRadius: 20,
    overflow: "hidden",
    marginBottom: 14,
    position: "relative",
  },
  camera: { flex: 1 },
  reticleOverlay: {
    ...StyleSheet.absoluteFillObject,
    alignItems: "center",
    justifyContent: "center",
  },
  reticleBox: {
    width: 220,
    height: 220,
    borderRadius: 20,
    borderWidth: 3,
    borderColor: "#10B981",
  },
  reticleHint: {
    color: "#FFFFFF",
    backgroundColor: "rgba(0,0,0,0.6)",
    paddingHorizontal: 14,
    paddingVertical: 6,
    borderRadius: 999,
    marginTop: 16,
    fontSize: 13,
  },
  permCard: {
    backgroundColor: "#1F2937",
    borderRadius: 18,
    padding: 24,
    alignItems: "center",
    marginTop: 40,
  },
  permTitle: { color: "#FFFFFF", fontSize: 18, fontWeight: "700", marginBottom: 8 },
  permDesc: { color: "#D1D5DB", fontSize: 14, textAlign: "center", lineHeight: 20, marginBottom: 16 },
  permBtn: {
    backgroundColor: "#10B981",
    paddingHorizontal: 20,
    paddingVertical: 12,
    borderRadius: 10,
  },
  permBtnText: { color: "#111827", fontWeight: "700", fontSize: 15 },
  manualCard: { backgroundColor: "#1F2937", borderRadius: 16, padding: 14 },
  manualLabel: { color: "#D1D5DB", fontSize: 12, marginBottom: 8 },
  manualRow: { flexDirection: "row", gap: 8 },
  input: {
    flex: 1,
    backgroundColor: "#111827",
    color: "#FFFFFF",
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 14,
  },
  sendBtn: {
    backgroundColor: "#1E4D3F",
    borderRadius: 10,
    paddingHorizontal: 16,
    justifyContent: "center",
  },
  sendBtnText: { color: "#FFFFFF", fontWeight: "700" },
});
