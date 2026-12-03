import type { ThemeColor } from "../services/userPrefsStore";
import { onColor } from "./colors";

export interface AppTheme {
  dark: boolean;
  colors: {
    brand: ThemeColor;
    onBrand: string;
    background: string;
    surface: string;
    elevated: string;
    text: string;
    muted: string;
    border: string;
    field: string;
  };
}

export function createAppTheme(themeColor: ThemeColor, dark: boolean): AppTheme {
  return {
    dark,
    colors: {
      brand: themeColor,
      onBrand: onColor(themeColor),
      background: dark ? "#101214" : "#FAF9F7",
      surface: dark ? "#1B1F23" : "#FFFFFF",
      elevated: dark ? "#252B31" : "#F9FAFB",
      text: dark ? "#F3F4F6" : "#111827",
      muted: dark ? "#B0B8C2" : "#6B7280",
      border: dark ? "#3A4149" : "#E5E7EB",
      field: dark ? "#252B31" : "#F9FAFB",
    },
  };
}
