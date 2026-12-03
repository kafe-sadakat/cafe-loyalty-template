const BIRTH_DATE_RE = /^(\d{2})\.(\d{2})\.(\d{4})$/;

export function parseBirthdayInput(value: string, today = new Date()): string {
  const match = BIRTH_DATE_RE.exec(value.trim());
  if (!match) throw new Error("Doğum tarihini GG.AA.YYYY biçiminde giriniz.");

  const day = Number(match[1]);
  const month = Number(match[2]);
  const year = Number(match[3]);
  const birthday = new Date(year, month - 1, day);
  if (
    birthday.getFullYear() !== year ||
    birthday.getMonth() !== month - 1 ||
    birthday.getDate() !== day
  ) {
    throw new Error("Geçerli bir doğum tarihi giriniz.");
  }

  const currentDate = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  if (birthday > currentDate) throw new Error("Doğum tarihi gelecekte olamaz.");

  const oldestYear = today.getFullYear() - 100;
  const lastDayOfOldestMonth = new Date(oldestYear, today.getMonth() + 1, 0).getDate();
  const oldestAllowed = new Date(
    oldestYear,
    today.getMonth(),
    Math.min(today.getDate(), lastDayOfOldestMonth)
  );
  if (birthday < oldestAllowed) throw new Error("Yaşınız 100'den büyük olamaz.");

  return `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

export function formatBirthday(isoDate: string | null | undefined): string {
  if (!isoDate) return "";
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate);
  if (!match) return "";
  return `${match[3]}.${match[2]}.${match[1]}`;
}
