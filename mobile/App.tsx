import { StatusBar } from "expo-status-bar";
import React, { useState } from "react";
import { ActivityIndicator, Pressable, SafeAreaView, StyleSheet, Text, View } from "react-native";
import { AuthProvider, useAuth } from "./src/context/AuthContext";
import { AuthScreen } from "./src/screens/AuthScreen";
import { CafeDetailScreen } from "./src/screens/CafeDetailScreen";
import { DiscoverScreen } from "./src/screens/DiscoverScreen";
import { ProfileScreen } from "./src/screens/ProfileScreen";
import { ScannerScreen } from "./src/screens/ScannerScreen";
import { WalletScreen } from "./src/screens/WalletScreen";
import { ThemeProvider, useAppTheme } from "./src/theme/ThemeContext";

type TabKey = "wallet" | "discover" | "scan" | "profile";

const MainShell: React.FC = () => {
  const { user, loading, guestMode, setGuestMode } = useAuth();
  const { theme } = useAppTheme();
  const [activeTab, setActiveTab] = useState<TabKey>("wallet");
  const [selectedCafeSlug, setSelectedCafeSlug] = useState<string | null>(null);

  if (loading) {
    return (
      <SafeAreaView style={[styles.center, { backgroundColor: theme.colors.background }]}>
        <ActivityIndicator size="large" color={theme.colors.brand} />
      </SafeAreaView>
    );
  }

  if (!user && !guestMode) {
    return (
      <SafeAreaView style={[styles.safe, { backgroundColor: theme.colors.background }]}>
        <StatusBar style={theme.dark ? "light" : "dark"} />
        <AuthScreen />
      </SafeAreaView>
    );
  }

  return (
    <SafeAreaView style={[styles.safe, { backgroundColor: theme.colors.background }]}>
      <StatusBar style={theme.dark ? "light" : "dark"} />
      <View
        style={[
          styles.topBar,
          { backgroundColor: theme.colors.surface, borderBottomColor: theme.colors.border },
        ]}
      >
        <Text style={[styles.topBrand, { color: theme.colors.brand }]}>☕ Kafe Sadakat</Text>
        {!user && guestMode && (
          <Pressable
            style={[styles.loginChip, { backgroundColor: theme.colors.brand }]}
            onPress={() => setGuestMode(false)}
          >
            <Text style={[styles.loginChipText, { color: theme.colors.onBrand }]}>Giriş Yap / Kayıt Ol</Text>
          </Pressable>
        )}
      </View>

      <View style={styles.body}>
        {selectedCafeSlug ? (
          <CafeDetailScreen
            slug={selectedCafeSlug}
            onBack={() => setSelectedCafeSlug(null)}
            onRequireAuth={() => {
              setSelectedCafeSlug(null);
              setGuestMode(false);
            }}
          />
        ) : guestMode && !user ? (
          <DiscoverScreen onOpenCafe={(slug) => setSelectedCafeSlug(slug)} />
        ) : activeTab === "wallet" ? (
          <WalletScreen
            onSelectCafe={(slug) => setSelectedCafeSlug(slug)}
            onGoDiscover={() => setActiveTab("discover")}
          />
        ) : activeTab === "discover" ? (
          <DiscoverScreen onOpenCafe={(slug) => setSelectedCafeSlug(slug)} />
        ) : activeTab === "scan" ? (
          <ScannerScreen onSuccessNavigateWallet={() => setActiveTab("wallet")} />
        ) : (
          <ProfileScreen />
        )}
      </View>

      {user && !selectedCafeSlug && (
        <View
          style={[
            styles.tabBar,
            { backgroundColor: theme.colors.surface, borderTopColor: theme.colors.border },
          ]}
        >
          {(
            [
              { key: "wallet", icon: "💳", label: "Cüzdanım" },
              { key: "discover", icon: "🧭", label: "Keşfet" },
              { key: "scan", icon: "📷", label: "QR Okut" },
              { key: "profile", icon: "👤", label: "Profil" },
            ] as const
          ).map((tab) => {
            const active = activeTab === tab.key;
            return (
              <Pressable
                key={tab.key}
                style={styles.tabItem}
                onPress={() => setActiveTab(tab.key)}
              >
                <Text style={styles.tabIcon}>{tab.icon}</Text>
                <Text
                  style={[
                    styles.tabLabel,
                    { color: active ? theme.colors.brand : theme.colors.muted },
                    active && styles.tabLabelActive,
                  ]}
                >
                  {tab.label}
                </Text>
              </Pressable>
            );
          })}
        </View>
      )}
    </SafeAreaView>
  );
};

export default function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <MainShell />
      </AuthProvider>
    </ThemeProvider>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: "#FAF9F7" },
  center: { flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: "#FAF9F7" },
  topBar: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    paddingHorizontal: 18,
    paddingVertical: 12,
    backgroundColor: "#FFFFFF",
    borderBottomWidth: 1,
    borderBottomColor: "#E5E7EB",
  },
  topBrand: { fontSize: 18, fontWeight: "700", color: "#1E4D3F" },
  loginChip: {
    backgroundColor: "#1E4D3F",
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 999,
  },
  loginChipText: { color: "#FFFFFF", fontSize: 12, fontWeight: "600" },
  body: { flex: 1 },
  tabBar: {
    flexDirection: "row",
    backgroundColor: "#FFFFFF",
    borderTopWidth: 1,
    borderTopColor: "#E5E7EB",
    paddingVertical: 8,
  },
  tabItem: { flex: 1, alignItems: "center", paddingVertical: 4 },
  tabIcon: { fontSize: 19, marginBottom: 2 },
  tabLabel: { fontSize: 11, color: "#6B7280", fontWeight: "500" },
  tabLabelActive: { color: "#1E4D3F", fontWeight: "700" },
});
