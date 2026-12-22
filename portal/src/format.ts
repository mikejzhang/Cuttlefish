const dateTime = new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeStyle: "short" });
const money = new Intl.NumberFormat("en-GB", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 4,
});

export function formatDateTime(iso: string): string {
  return dateTime.format(new Date(iso));
}

/** Dollars from the API's decimal strings, for example "0.012500" as "US$0.0125". */
export function formatUsd(amount: string): string {
  return money.format(Number(amount));
}

/** An event kind for reading: "state_changed" as "State changed". */
export function humanise(kind: string): string {
  const words = kind.replaceAll("_", " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}
