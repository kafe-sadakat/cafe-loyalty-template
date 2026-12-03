import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { mobileApi } from "../services/api";
import { cacheWallet, getCachedWallet } from "../services/storage";
import { useAppTheme } from "../theme/ThemeContext";
import { WalletCard, WalletResponse } from "../types/api";

interface Props {
  onSelectCafe: (slug: string) => void;
  onGoDiscover: () => void;
}

export const WalletScreen: React.FC<Props> = ({ onSelectCafe, onGoDiscover }) => {
  const { theme } = useAppTheme();
  const [wallet, setWallet] = useState<WalletResponse | null>(null);
  const [offlineCached, setOfflineCached] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  const loadWallet = useCallback(async () => {
    try {
      const fresh = await mobileApi.getWallet();
      setWallet(fresh);
      setOfflineCached(false);
      await cacheWallet(fresh);
    } catch {
      const cached = await getCachedWallet();
      if (cached) {
        setWallet(cached);
        setOfflineCached(true);
      }
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadWallet();
  }, [loadWallet]);

  if (loading) {
    return (
      <View style={[styles.center, { backgroundColor: theme.colors.background }]}>
        <ActivityIndicator size="large" color={theme.colors.brand} />
      </View>
    );
  }

  const tier = wallet?.global_tier;

  return (
    <ScrollView
      style={[styles.screen, { backgroundColor: theme.colors.background }]}
      contentContainerStyle={styles.content}
      refreshControl={
        <RefreshControl
          refreshing={refreshing}
          onRefresh={() => {
            setRefreshing(true);
            loadWallet();
          }}
        />
      }
    >
      {offlineCached && (
        <View style={styles.offlineBanner}>
          <Text style={styles.offlineText}>
            Çevrimdışı mod: Kartlarınız cihaz belleğinden gösteriliyor.
          </Text>
        </View>
      )}

      {wallet?.birthday_gift?.active && (
        <View style={[styles.birthdayBanner, { backgroundColor: theme.colors.brand }]}>
          <Text style={{ color: theme.colors.onBrand, fontSize: 15, fontWeight: "700" }}>
            {wallet.birthday_gift.message}
          </Text>
        </View>
      )}

      {tier && (
        <View style={styles.tierCard}>
          <View style={styles.tierRow}>
            <View>
              <Text style={styles.greeting}>Merhaba, {wallet?.user.full_name}</Text>
              <Text style={[styles.tierTitle, { color: tier.badge_color }]}>★ {tier.name}</Text>
            </View>
            <View style={styles.rewardCountPill}>
              <Text style={styles.rewardCountNum}>{wallet?.summary.total_usable_rewards ?? 0}</Text>
              <Text style={styles.rewardCountLabel}>Hazır İkram</Text>
            </View>
          </View>

          <View style={styles.progressTrack}>
            <View style={[styles.progressFill, { width: `${tier.progress_pct}%` }]} />
          </View>
          <Text style={styles.tierSub}>
            {tier.next_tier_name
              ? `${tier.next_tier_name} seviyesine ${tier.stamps_to_next} damga kaldı`
              : "En yüksek sadakat seviyesindesiniz!"}
          </Text>
        </View>
      )}

      <Text style={[styles.sectionTitle, { color: theme.colors.text }]}>Sadakat Kartlarım</Text>

      {!wallet || wallet.cards.length === 0 ? (
        <View style={[styles.emptyBox, { backgroundColor: theme.colors.surface, borderColor: theme.colors.border }]}>
          <Text style={styles.emptyEmoji}>☕</Text>
          <Text style={[styles.emptyTitle, { color: theme.colors.text }]}>Henüz bir kafe kartınız yok</Text>
          <Text style={[styles.emptyDesc, { color: theme.colors.muted }]}>
            Anlaşmalı kafeleri keşfederek tek dokunuşla katılabilir veya kasadaki QR kodu okutabilirsiniz.
          </Text>
          <Pressable style={[styles.discoverBtn, { backgroundColor: theme.colors.brand }]} onPress={onGoDiscover}>
            <Text style={[styles.discoverBtnText, { color: theme.colors.onBrand }]}>Kafeleri Keşfet</Text>
          </Pressable>
        </View>
      ) : (
        wallet.cards.map((card: WalletCard) => (
          <Pressable
            key={card.cafe_slug}
            style={[
              styles.loyaltyCard,
              { borderLeftColor: card.accent_color, backgroundColor: theme.colors.surface, borderColor: theme.colors.border },
            ]}
            onPress={() => onSelectCafe(card.cafe_slug)}
          >
            <View style={styles.cardHeader}>
              <View>
                <Text style={[styles.cafeName, { color: theme.colors.text }]}>{card.cafe_name}</Text>
                {!!(card.district || card.city) && (
                  <Text style={[styles.cafeLocation, { color: theme.colors.muted }]}>
                    {[card.district, card.city].filter(Boolean).join(", ")}
                  </Text>
                )}
              </View>
              {card.usable_rewards_count > 0 && (
                <View style={styles.readyBadge}>
                  <Text style={styles.readyBadgeText}>🎁 {card.usable_rewards_count} Hediye Hazır</Text>
                </View>
              )}
            </View>

            <View style={styles.stampsGrid}>
              {Array.from({ length: card.stamp_target }).map((_, idx) => {
                const filled = idx < card.current_stamps;
                return (
                  <View
                    key={idx}
                    style={[
                      styles.stampDot,
                      filled && { backgroundColor: card.accent_color, borderColor: card.accent_color },
                    ]}
                  >
                    <Text style={[styles.stampDotText, filled && { color: "#FFFFFF" }]}>
                      {filled ? "☕" : idx + 1}
                    </Text>
                  </View>
                );
              })}
            </View>

            <View style={styles.cardFooter}>
              <Text style={[styles.rewardHint, { color: theme.colors.muted }]}>Ödül: {card.reward_name}</Text>
              <Text style={[styles.stampFraction, { color: theme.colors.text }]}>
                {card.current_stamps} / {card.stamp_target} Damga
              </Text>
            </View>
          </Pressable>
        ))
      )}
    </ScrollView>
  );
};

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: "#FAF9F7" },
  content: { padding: 18, paddingBottom: 40 },
  center: { flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: "#FAF9F7" },
  offlineBanner: {
    backgroundColor: "#FEF3C7",
    padding: 10,
    borderRadius: 10,
    marginBottom: 14,
  },
  birthdayBanner: {
    minHeight: 44,
    justifyContent: "center",
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderRadius: 12,
    marginBottom: 16,
  },
  offlineText: { color: "#92400E", fontSize: 13, fontWeight: "500" },
  tierCard: {
    backgroundColor: "#111827",
    borderRadius: 18,
    padding: 18,
    marginBottom: 22,
  },
  tierRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  greeting: { color: "#D1D5DB", fontSize: 13, marginBottom: 4 },
  tierTitle: { fontSize: 20, fontWeight: "700" },
  rewardCountPill: {
    backgroundColor: "#1F2937",
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 12,
    alignItems: "center",
  },
  rewardCountNum: { color: "#10B981", fontSize: 20, fontWeight: "700" },
  rewardCountLabel: { color: "#9CA3AF", fontSize: 11 },
  progressTrack: {
    height: 7,
    backgroundColor: "#374151",
    borderRadius: 4,
    marginTop: 14,
    overflow: "hidden",
  },
  progressFill: { height: "100%", backgroundColor: "#10B981" },
  tierSub: { color: "#9CA3AF", fontSize: 12, marginTop: 8 },
  sectionTitle: { fontSize: 18, fontWeight: "700", color: "#111827", marginBottom: 12 },
  emptyBox: {
    backgroundColor: "#FFFFFF",
    borderRadius: 16,
    padding: 28,
    alignItems: "center",
    borderWidth: 1,
    borderColor: "#E5E7EB",
  },
  emptyEmoji: { fontSize: 38, marginBottom: 10 },
  emptyTitle: { fontSize: 17, fontWeight: "700", color: "#111827", marginBottom: 6 },
  emptyDesc: { fontSize: 14, color: "#6B7280", textAlign: "center", lineHeight: 20, marginBottom: 16 },
  discoverBtn: {
    backgroundColor: "#1E4D3F",
    paddingHorizontal: 20,
    paddingVertical: 12,
    borderRadius: 10,
  },
  discoverBtnText: { color: "#FFFFFF", fontWeight: "600", fontSize: 14 },
  loyaltyCard: {
    backgroundColor: "#FFFFFF",
    borderRadius: 16,
    padding: 16,
    marginBottom: 14,
    borderWidth: 1,
    borderColor: "#E5E7EB",
    borderLeftWidth: 5,
  },
  cardHeader: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start" },
  cafeName: { fontSize: 17, fontWeight: "700", color: "#111827" },
  cafeLocation: { fontSize: 12, color: "#6B7280", marginTop: 2 },
  readyBadge: {
    backgroundColor: "#DCFCE7",
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 999,
  },
  readyBadgeText: { color: "#166534", fontSize: 12, fontWeight: "700" },
  stampsGrid: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginVertical: 14 },
  stampDot: {
    width: 38,
    height: 38,
    borderRadius: 19,
    borderWidth: 1.5,
    borderColor: "#D1D5DB",
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: "#F9FAFB",
  },
  stampDotText: { fontSize: 13, fontWeight: "600", color: "#9CA3AF" },
  cardFooter: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  rewardHint: { fontSize: 13, color: "#4B5563", flex: 1 },
  stampFraction: { fontSize: 13, fontWeight: "700", color: "#111827" },
});
