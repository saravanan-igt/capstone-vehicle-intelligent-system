const LOCALE_FOR_CURRENCY: Record<string, string> = {
  INR: "en-IN",
  USD: "en-US",
  GBP: "en-GB",
  AED: "en-AE",
  AUD: "en-AU",
  CAD: "en-CA",
  EUR: "de-DE",
};

export function money(
  value: string | number | null | undefined,
  currency = "INR",
): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  const code = (currency || "INR").toUpperCase();
  const locale = LOCALE_FOR_CURRENCY[code] ?? "en-US";
  try {
    return new Intl.NumberFormat(locale, {
      style: "currency",
      currency: code,
      maximumFractionDigits: 2,
    }).format(n);
  } catch {
    return `${code} ${n.toFixed(2)}`;
  }
}

export function percent(rate: string | null | undefined): string {
  if (!rate) return "—";
  return `${(Number(rate) * 100).toFixed(2)}%`;
}

export function dateTime(iso: string): string {
  return new Date(iso).toLocaleString("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function humanize(code: string): string {
  return code
    .replace(/[_.]/g, " ")
    .toLowerCase()
    .replace(/^\w/, (c) => c.toUpperCase());
}
