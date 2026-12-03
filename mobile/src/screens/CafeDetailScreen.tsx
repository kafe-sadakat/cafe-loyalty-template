import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { useAuth } from "../context/AuthContext";
import { mobileApi } from "../services/api";
import { CafeDetailResponse } from "../types/api";
import { useAppTheme } from "../theme/ThemeContext";

interface Props {
  slug: string;
  onBack: () => void;
  onRequireAuth: () => void;
}

export const CafeDetailScreen: React.FC<Props> = ({ slug, onBack, onRequireAuth }) => {
  const { user } = useAuth();
  const { theme } = useAppTheme();
  const [detail, setDetail] = useState<CafeDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [redeemModal, setRedeemModal] = useState(false);
  const [staffToken, setStaffToken] = useState("");

  const loadDetail = useCallback(async () => {
    setLoading(true);
    try {
      const res = await mobileApi.getCafeDetail(slug, Boolean(user));
      setDetail(res);
    } catch (err) {
      Alert.alert("Hata", err instanceof Error ? err.message : "Kafe bilgisi alınamadı.");
      onBack();
    } finally {
      setLoading(false);
    }
  }, [slug, user, onBack]);

  useEffect(() => {
    loadDetail();
  }, [loadDetail]);

  const handleJoin = async () => {
    if (!user) {
      onRequireAuth();
      return;
    }
    setBusy(true);
    try {
      const res = await mobileApi.joinCafe(slug);
      Alert.alert("Tebrikler", res.message);
      await loadDetail();
    } catch (err) {
      Alert.alert("Hata", err instanceof Error ? err.message : "Katılım başarısız.");
    } finally {
      setBusy(false);
    }
  };

  const handleRedeem = async () => {
    if (!staffToken.trim()) return;
    setBusy(true);
    try {
      const res = await mobileApi.redeemReward(slug, staffToken.trim());
      setRedeemModal(false);
      setStaffToken("");
      Alert.alert("Afiyet Olsun! ☕", res.message);
      await loadDetail();
    } catch (err) {
      Alert.alert("Ödül Kullanımı", err instanceof Error ? err.message : "Doğrulanamadı.");
    } finally {
      setBusy(false);
    }
  };

  if (loading || !detail) {
    return (
      <View style={[styles.center, { backgroundColor: theme.colors.background }]}>
        <ActivityIndicator size="large" color={theme.colors.brand} />
      </View>
    );
  }

  const { cafe, card, joined, campaigns, products } = detail;

  return (
    <ScrollView style={[styles.screen, { backgroundColor: theme.colors.background }]} contentContainerStyle={styles.content}>
      <Pressable onPress={onBack} style={styles.backRow}>
        <Text style={[styles.backText, { color: theme.colors.brand }]}>← Geri Dön</Text>
      </Pressable>

      <View style={[styles.heroCard, { backgroundColor: cafe.accent_color }]}>
        <Text style={styles.heroName}>{cafe.name}</Text>
        {!!cafe.address && <Text style={styles.heroAddr}>{cafe.address}</Text>}
        <Text style={styles.heroRule}>
          Hedef: {cafe.stamp_target} Damga = {cafe.reward_name}
        </Text>

        {joined && card ? (
          <View style={styles.memberBox}>
            <Text style={styles.memberStamps}>
              Damganız: {card.current_stamps} / {card.stamp_target}
            </Text>
            {card.usable_rewards_count > 0 && (
              <Pressable style={styles.redeemBtn} onPress={() => setRedeemModal(true)}>
                <Text style={styles.redeemBtnText}>
                  🎁 {card.usable_rewards_count} Hazır Hediyeyi Kasada Kullan
                </Text>
              </Pressable>
            )}
          </View>
        ) : (
          <Pressable
            style={[styles.joinBtn, { backgroundColor: theme.colors.brand }]}
            onPress={handleJoin}
            disabled={busy}
          >
            <Text style={[styles.joinBtnText, { color: theme.colors.onBrand }]}>
              {user ? "Sadakat Programına Katıl" : "Giriş Yap ve Programa Katıl"}
            </Text>
          </Pressable>
        )}
      </View>

      {campaigns.length > 0 && (
        <View style={styles.section}>
          <Text style={[styles.sectionTitle, { color: theme.colors.text }]}>Kampanyalar</Text>
          {campaigns.map((c) => (
            <View
              key={c.id}
              style={[styles.itemCard, { backgroundColor: theme.colors.surface, borderColor: theme.colors.border }]}
            >
              <Text style={styles.badge}>{c.badge}</Text>
              <Text style={[styles.itemTitle, { color: theme.colors.text }]}>{c.title}</Text>
              <Text style={[styles.itemDesc, { color: theme.colors.muted }]}>{c.description}</Text>
            </View>
          ))}
        </View>
      )}

      <View style={styles.section}>
        <Text style={[styles.sectionTitle, { color: theme.colors.text }]}>Menü</Text>
        {products.length === 0 ? (
          <Text style={[styles.muted, { color: theme.colors.muted }]}>Menü ürünleri yakında eklenecek.</Text>
        ) : (
          products.map((p) => (
            <View
              key={p.id}
              style={[styles.menuRow, { backgroundColor: theme.colors.surface, borderColor: theme.colors.border }]}
            >
              <View style={{ flex: 1 }}>
                <Text style={[styles.itemTitle, { color: theme.colors.text }]}>{p.name}</Text>
                {!!p.description && <Text style={[styles.itemDesc, { color: theme.colors.muted }]}>{p.description}</Text>}
              </View>
              <Text style={[styles.priceText, { color: theme.colors.brand }]}>
                {(p.discount_price ?? p.price).toFixed(0)} ₺
              </Text>
            </View>
          ))
        )}
      </View>

      <Modal visible={redeemModal} transparent animationType="fade">
        <View style={styles.modalBackdrop}>
          <View style={[styles.modalSheet, { backgroundColor: theme.colors.surface }]}>
            <Text style={[styles.modalTitle, { color: theme.colors.text }]}>Ücretsiz Ödül Teslimi</Text>
            <Text style={[styles.itemDesc, { color: theme.colors.muted }]}>
              Kasiyerin personel doğrulama kodunu girin veya personel kartını okutun:
            </Text>
            <TextInput
              style={[
                styles.input,
                { backgroundColor: theme.colors.field, borderColor: theme.colors.border, color: theme.colors.text },
              ]}
              placeholder="Personel doğrulama kodu"
              value={staffToken}
              onChangeText={setStaffToken}
              autoCapitalize="none"
            />
            <Pressable style={[styles.confirmBtn, { backgroundColor: theme.colors.brand }]} onPress={handleRedeem} disabled={busy}>
              <Text style={[styles.confirmBtnText, { color: theme.colors.onBrand }]}>Ödülü Onayla</Text>
            </Pressable>
            <Pressable onPress={() => setRedeemModal(false)} style={styles.cancelBtn}>
              <Text style={[styles.cancelBtnText, { color: theme.colors.muted }]}>Vazgeç</Text>
            </Pressable>
          </View>
        </View>
      </Modal>
    </ScrollView>
  );
};

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: "#FAF9F7" },
  content: { padding: 16, paddingBottom: 40 },
  center: { flex: 1, alignItems: "center", justifyContent: "center" },
  backRow: { marginBottom: 12 },
  backText: { color: "#1E4D3F", fontSize: 15, fontWeight: "600" },
  heroCard: { borderRadius: 18, padding: 20, marginBottom: 20 },
  heroName: { color: "#FFFFFF", fontSize: 22, fontWeight: "700" },
  heroAddr: { color: "#E5E7EB", fontSize: 13, marginTop: 4 },
  heroRule: { color: "#FFFFFF", fontSize: 14, fontWeight: "600", marginTop: 10 },
  memberBox: {
    marginTop: 14,
    backgroundColor: "rgba(255,255,255,0.16)",
    padding: 12,
    borderRadius: 12,
  },
  memberStamps: { color: "#FFFFFF", fontSize: 16, fontWeight: "700" },
  redeemBtn: {
    marginTop: 10,
    backgroundColor: "#FFFFFF",
    paddingVertical: 11,
    borderRadius: 10,
    alignItems: "center",
  },
  redeemBtnText: { color: "#111827", fontWeight: "700", fontSize: 14 },
  joinBtn: {
    marginTop: 14,
    backgroundColor: "#FFFFFF",
    paddingVertical: 12,
    borderRadius: 10,
    alignItems: "center",
  },
  joinBtnText: { color: "#111827", fontWeight: "700", fontSize: 15 },
  section: { marginBottom: 20 },
  sectionTitle: { fontSize: 18, fontWeight: "700", color: "#111827", marginBottom: 10 },
  itemCard: {
    backgroundColor: "#FFFFFF",
    borderRadius: 12,
    padding: 14,
    marginBottom: 10,
    borderWidth: 1,
    borderColor: "#E5E7EB",
  },
  badge: {
    alignSelf: "flex-start",
    backgroundColor: "#ECFDF5",
    color: "#065F46",
    fontSize: 11,
    fontWeight: "700",
    paddingHorizontal: 8,
    paddingVertical: 3,
    borderRadius: 6,
    marginBottom: 6,
  },
  itemTitle: { fontSize: 15, fontWeight: "700", color: "#111827" },
  itemDesc: { fontSize: 13, color: "#4B5563", marginTop: 4, lineHeight: 19 },
  menuRow: {
    flexDirection: "row",
    alignItems: "center",
    backgroundColor: "#FFFFFF",
    padding: 14,
    borderRadius: 12,
    marginBottom: 8,
    borderWidth: 1,
    borderColor: "#E5E7EB",
  },
  priceText: { fontSize: 16, fontWeight: "700", color: "#1E4D3F", marginLeft: 12 },
  muted: { color: "#6B7280", fontSize: 14 },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(0,0,0,0.5)",
    justifyContent: "center",
    padding: 24,
  },
  modalSheet: { backgroundColor: "#FFFFFF", borderRadius: 16, padding: 20 },
  modalTitle: { fontSize: 18, fontWeight: "700", color: "#111827", marginBottom: 6 },
  input: {
    borderWidth: 1,
    borderColor: "#D1D5DB",
    borderRadius: 10,
    padding: 12,
    marginTop: 12,
    fontSize: 15,
  },
  confirmBtn: {
    backgroundColor: "#1E4D3F",
    borderRadius: 10,
    paddingVertical: 13,
    alignItems: "center",
    marginTop: 12,
  },
  confirmBtnText: { color: "#FFFFFF", fontWeight: "700", fontSize: 15 },
  cancelBtn: { paddingVertical: 10, alignItems: "center", marginTop: 4 },
  cancelBtnText: { color: "#6B7280", fontWeight: "600" },
});
