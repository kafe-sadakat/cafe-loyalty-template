jest.mock("@react-native-async-storage/async-storage", () =>
  require("@react-native-async-storage/async-storage/jest/async-storage-mock")
);

import { THEME_COLORS } from "../../services/userPrefsStore";
import { contrastRatio } from "../colors";
import { createAppTheme } from "../createTheme";

describe("theme generation", () => {
  it.each(THEME_COLORS)("generates readable brand text for %s", (color) => {
    const theme = createAppTheme(color, false);
    expect(theme.colors.brand).toBe(color);
    expect(contrastRatio(theme.colors.onBrand, theme.colors.brand)).toBeGreaterThanOrEqual(4.5);
  });

  it("uses dark surfaces without changing the selected brand", () => {
    const theme = createAppTheme("#0077B6", true);
    expect(theme.dark).toBe(true);
    expect(theme.colors.brand).toBe("#0077B6");
    expect(theme.colors.background).toBe("#101214");
    expect(theme.colors.text).toBe("#F3F4F6");
  });
});
