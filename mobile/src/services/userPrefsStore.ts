import AsyncStorage from "@react-native-async-storage/async-storage";

export const DEFAULT_THEME_COLOR = "#FB5607" as const;
export const USER_PREFS_KEY = "@sadakat/user_prefs_v1";

export const THEME_COLORS = [
  "#FB5607",
  "#6F4E37",
  "#1E4D3F",
  "#1D3557",
  "#0077B6",
  "#0B7A75",
  "#9D0208",
  "#C9184A",
  "#6A4C93",
  "#343A40",
] as const;

export type ThemeColor = (typeof THEME_COLORS)[number];
export const THEME_COLOR_NAMES: Record<ThemeColor, string> = {
  "#FB5607": "Turuncu",
  "#6F4E37": "Espresso",
  "#1E4D3F": "Orman",
  "#1D3557": "Gece Mavisi",
  "#0077B6": "Okyanus",
  "#0B7A75": "Petrol",
  "#9D0208": "Vişne",
  "#C9184A": "Gül",
  "#6A4C93": "Mor",
  "#343A40": "Antrasit",
};
export type AppearancePreference = "system" | "light" | "dark";

export interface UserPrefs {
  themeColor: ThemeColor;
  appearance: AppearancePreference;
}

export const DEFAULT_USER_PREFS: UserPrefs = {
  themeColor: DEFAULT_THEME_COLOR,
  appearance: "system",
};

function isThemeColor(value: unknown): value is ThemeColor {
  return typeof value === "string" && THEME_COLORS.some((color) => color === value);
}

function isAppearance(value: unknown): value is AppearancePreference {
  return value === "system" || value === "light" || value === "dark";
}

export function migrateUserPrefs(raw: string | null): UserPrefs {
  if (!raw) return { ...DEFAULT_USER_PREFS };

  try {
    const saved: unknown = JSON.parse(raw);
    if (!saved || typeof saved !== "object") return { ...DEFAULT_USER_PREFS };
    const prefs = saved as Record<string, unknown>;
    return {
      themeColor: isThemeColor(prefs.themeColor) ? prefs.themeColor : DEFAULT_THEME_COLOR,
      appearance: isAppearance(prefs.appearance) ? prefs.appearance : DEFAULT_USER_PREFS.appearance,
    };
  } catch {
    return { ...DEFAULT_USER_PREFS };
  }
}

export async function loadUserPrefs(): Promise<UserPrefs> {
  return migrateUserPrefs(await AsyncStorage.getItem(USER_PREFS_KEY));
}

export async function saveUserPrefs(prefs: UserPrefs): Promise<void> {
  await AsyncStorage.setItem(USER_PREFS_KEY, JSON.stringify(migrateUserPrefs(JSON.stringify(prefs))));
}
