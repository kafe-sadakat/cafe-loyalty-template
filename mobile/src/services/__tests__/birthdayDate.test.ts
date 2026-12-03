import { formatBirthday, parseBirthdayInput } from "../birthdayDate";

describe("birthday date validation", () => {
  const today = new Date(2026, 11, 3);

  it("accepts a real date and stores it in ISO format", () => {
    expect(parseBirthdayInput("29.02.2000", today)).toBe("2000-02-29");
  });

  it.each(["31.02.1990", "03.12.2027", "02.12.1926", "3.12.1990"])(
    "rejects invalid date %s",
    (value) => {
      expect(() => parseBirthdayInput(value, today)).toThrow();
    }
  );

  it("formats a saved ISO date for the profile", () => {
    expect(formatBirthday("1990-12-01")).toBe("01.12.1990");
  });
});
