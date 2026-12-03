import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  FlatList,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { useAuth } from "../context/AuthContext";
import { mobileApi } from "../services/api";
import { CafeSummary } from "../types/api";
import { useAppTheme } from "../theme/ThemeContext";

interface Props {
  onOpenCafe: (slug: string) => void;
}

export const DiscoverScreen: React.FC<Props> = ({ onOpenCafe }) => {
  const { user } = useAuth();
  const { theme } = useAppTheme();
  const [query, setQuery] = useState("");
  const [cafes, setCafes] = useState<CafeSummary[]>([]);
  const [loading, setLoading] = useState(true);

  const fetchCafes = useCallback(
    async (search = "") => {
      setLoading(true);
      try {
        const res = await mobileApi.listCafes(search, "", Boolean(user));
        setCafes(res.cafes);
      } catch {
        setCafes([]);
      } finally {
        setLoading(false);
      }
    },
    [user]
  );

  useEffect(() => {
    fetchCafes("");
  }, [fetchCafes]);

  return (
    <View style={[styles.screen, { backgroundColor: theme.colors.background }]}>
      <View style={styles.searchRow}>
        <TextInput
          style={[
            styles.searchInput,
            { backgroundColor: theme.colors.surface, borderColor: theme.colors.border, color: theme.colors.text },
          ]}
          placeholderTextColor={theme.colors.muted}
          placeholder="Kafe adı, ilçe veya şehir ara..."
          value={query}
          onChangeText={setQuery}
          onSubmitEditing={() => fetchCafes(query)}
          returnKeyType="search"
        />
        <Pressable style={[styles.searchBtn, { backgroundColor: theme.colors.brand }]} onPress={() => fetchCafes(query)}>
          <Text style={[styles.searchBtnText, { color: theme.colors.onBrand }]}>Ara</Text>
        </Pressable>
      </View>

      {loading ? (
        <View style={styles.center}>
          <ActivityIndicator size="large" color={theme.colors.brand} />
        </View>
      ) : (
        <FlatList
          data={cafes}
          keyExtractor={(item) => item.slug}
          contentContainerStyle={styles.listContent}
          ListEmptyComponent={
            <Text style={[styles.emptyText, { color: theme.colors.muted }]}>Aramanızla eşleşen aktif kafe bulunamadı.</Text>
          }
          renderItem={({ item }) => (
            <Pressable
              style={[
                styles.cafeRow,
                { backgroundColor: theme.colors.surface, borderColor: theme.colors.border },
              ]}
              onPress={() => onOpenCafe(item.slug)}
            >
              <View style={[styles.colorAvatar, { backgroundColor: item.accent_color }]}>
                <Text style={styles.avatarLetter}>{item.name.slice(0, 1).toUpperCase()}</Text>
              </View>
              <View style={styles.cafeInfo}>
                <Text style={[styles.cafeTitle, { color: theme.colors.text }]}>{item.name}</Text>
                <Text style={[styles.cafeMeta, { color: theme.colors.muted }]}>
                  {[item.district, item.city].filter(Boolean).join(", ") || "Türkiye"}
                </Text>
                <Text style={[styles.rewardLine, { color: theme.colors.brand }]}>
                  {item.stamp_target} damgaya {item.reward_name}
                </Text>
              </View>
              <View style={styles.statusCol}>
                {item.joined ? (
                  <Text style={styles.joinedPill}>
                    {item.current_stamps}/{item.stamp_target}
                  </Text>
                ) : (
                  <Text style={[styles.inspectLink, { color: theme.colors.brand }]}>İncele →</Text>
                )}
              </View>
            </Pressable>
          )}
        />
      )}
    </View>
  );
};

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: "#FAF9F7" },
  searchRow: { flexDirection: "row", padding: 16, gap: 8 },
  searchInput: {
    flex: 1,
    backgroundColor: "#FFFFFF",
    borderRadius: 12,
    borderWidth: 1,
    borderColor: "#D1D5DB",
    paddingHorizontal: 14,
    paddingVertical: 11,
    fontSize: 15,
  },
  searchBtn: {
    backgroundColor: "#1E4D3F",
    borderRadius: 12,
    paddingHorizontal: 18,
    justifyContent: "center",
  },
  searchBtnText: { color: "#FFFFFF", fontWeight: "600" },
  center: { flex: 1, alignItems: "center", justifyContent: "center" },
  listContent: { paddingHorizontal: 16, paddingBottom: 32 },
  emptyText: { textAlign: "center", color: "#6B7280", marginTop: 36, fontSize: 14 },
  cafeRow: {
    flexDirection: "row",
    alignItems: "center",
    backgroundColor: "#FFFFFF",
    borderRadius: 14,
    padding: 14,
    marginBottom: 10,
    borderWidth: 1,
    borderColor: "#E5E7EB",
  },
  colorAvatar: {
    width: 46,
    height: 46,
    borderRadius: 23,
    alignItems: "center",
    justifyContent: "center",
    marginRight: 12,
  },
  avatarLetter: { color: "#FFFFFF", fontSize: 19, fontWeight: "700" },
  cafeInfo: { flex: 1 },
  cafeTitle: { fontSize: 16, fontWeight: "700", color: "#111827" },
  cafeMeta: { fontSize: 12, color: "#6B7280", marginTop: 2 },
  rewardLine: { fontSize: 13, color: "#1E4D3F", fontWeight: "500", marginTop: 4 },
  statusCol: { marginLeft: 8 },
  joinedPill: {
    backgroundColor: "#ECFDF5",
    color: "#065F46",
    fontWeight: "700",
    fontSize: 12,
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
  },
  inspectLink: { color: "#1E4D3F", fontWeight: "600", fontSize: 13 },
});
