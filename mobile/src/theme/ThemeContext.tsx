import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { Alert, useColorScheme } from "react-native";
import {
  AppearancePreference,
  DEFAULT_USER_PREFS,
  ThemeColor,
  UserPrefs,
  loadUserPrefs,
  saveUserPrefs,
} from "../services/userPrefsStore";
import { AppTheme, createAppTheme } from "./createTheme";

interface ThemeContextValue {
  prefs: UserPrefs;
  theme: AppTheme;
  setThemeColor: (themeColor: ThemeColor) => Promise<void>;
  setAppearance: (appearance: AppearancePreference) => Promise<void>;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export const ThemeProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [prefs, setPrefs] = useState<UserPrefs>(DEFAULT_USER_PREFS);
  const systemScheme = useColorScheme();

  useEffect(() => {
    let active = true;
    loadUserPrefs()
      .then((loaded) => {
        if (active) setPrefs(loaded);
      })
      .catch((error: unknown) => {
        Alert.alert(
          "Görünüm tercihleri",
          error instanceof Error ? error.message : "Tercihler yüklenemedi."
        );
      });
    return () => {
      active = false;
    };
  }, []);

  const updatePrefs = useCallback(async (next: UserPrefs) => {
    await saveUserPrefs(next);
    setPrefs(next);
  }, []);

  const setThemeColor = useCallback(
    async (themeColor: ThemeColor) => updatePrefs({ ...prefs, themeColor }),
    [prefs, updatePrefs]
  );
  const setAppearance = useCallback(
    async (appearance: AppearancePreference) => updatePrefs({ ...prefs, appearance }),
    [prefs, updatePrefs]
  );

  const dark = prefs.appearance === "dark" || (prefs.appearance === "system" && systemScheme === "dark");
  const theme = useMemo(
    () => createAppTheme(prefs.themeColor, dark),
    [dark, prefs.themeColor]
  );

  const value = useMemo(
    () => ({ prefs, theme, setThemeColor, setAppearance }),
    [prefs, theme, setThemeColor, setAppearance]
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
};

export function useAppTheme(): ThemeContextValue {
  const context = useContext(ThemeContext);
  if (!context) throw new Error("useAppTheme must be used inside ThemeProvider");
  return context;
}
