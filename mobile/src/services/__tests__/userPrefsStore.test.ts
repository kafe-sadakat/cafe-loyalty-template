jest.mock("@react-native-async-storage/async-storage", () =>
  require("@react-native-async-storage/async-storage/jest/async-storage-mock")
);

import {
  DEFAULT_THEME_COLOR,
  THEME_COLORS,
  migrateUserPrefs,
} from "../userPrefsStore";

describe("user preferences migration", () => {
  it("keeps a valid color and appearance while ignoring removed legacy fields", () => {
    expect(
      migrateUserPrefs(
        JSON.stringify({
          themeColor: "#6F4E37",
          appearance: "dark",
          studentDocName: "student-card.png",
        })
      )
    ).toEqual({ themeColor: "#6F4E37", appearance: "dark" });
  });

  it("replaces unknown colors and appearance values with safe defaults", () => {
    expect(
      migrateUserPrefs(JSON.stringify({ themeColor: "#FFFFFF", appearance: "auto" }))
    ).toEqual({ themeColor: DEFAULT_THEME_COLOR, appearance: "system" });
  });

  it("contains exactly the supported ten theme colors", () => {
    expect(THEME_COLORS).toEqual([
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
    ]);
  });
});
