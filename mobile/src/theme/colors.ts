import type { ThemeColor } from "../services/userPrefsStore";

type RGB = { red: number; green: number; blue: number };

function toRgb(hex: string): RGB {
  const clean = hex.replace("#", "");
  return {
    red: parseInt(clean.slice(0, 2), 16) / 255,
    green: parseInt(clean.slice(2, 4), 16) / 255,
    blue: parseInt(clean.slice(4, 6), 16) / 255,
  };
}

function linearize(channel: number): number {
  return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
}

function luminance(color: string): number {
  const rgb = toRgb(color);
  return (
    0.2126 * linearize(rgb.red) +
    0.7152 * linearize(rgb.green) +
    0.0722 * linearize(rgb.blue)
  );
}

export function contrastRatio(first: string, second: string): number {
  const values = [luminance(first), luminance(second)].sort((a, b) => b - a);
  return (values[0] + 0.05) / (values[1] + 0.05);
}

export function ensureContrast(foreground: string, background: string, minimum = 4.5): string {
  if (contrastRatio(foreground, background) >= minimum) return foreground;
  const blackRatio = contrastRatio("#000000", background);
  const whiteRatio = contrastRatio("#FFFFFF", background);
  return blackRatio >= whiteRatio ? "#000000" : "#FFFFFF";
}

export function onColor(background: ThemeColor): string {
  return ensureContrast("#FFFFFF", background);
}
