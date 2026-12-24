const TAIPEI = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Taipei",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
});

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

export function formatTaipeiTime(iso: string): string {
  return TAIPEI.format(new Date(iso));
}

export function formatDuration(milliseconds: number): string {
  if (milliseconds < MINUTE) return "不到 1 分鐘";
  const days = Math.floor(milliseconds / DAY);
  const hours = Math.floor((milliseconds % DAY) / HOUR);
  const minutes = Math.floor((milliseconds % HOUR) / MINUTE);
  if (days > 0) return hours > 0 ? `${days} 天 ${hours} 小時` : `${days} 天`;
  if (hours > 0) return minutes > 0 ? `${hours} 小時 ${minutes} 分鐘` : `${hours} 小時`;
  return `${minutes} 分鐘`;
}

export function elapsedBetween(fromIso: string, toIso: string): string {
  return formatDuration(Math.max(0, Date.parse(toIso) - Date.parse(fromIso)));
}

export function formatDays(days: number): string {
  return formatDuration(days * DAY);
}

export function formatPercent(rate: number): string {
  return `${Math.round(rate * 100)}%`;
}

export function shortId(id: string): string {
  return id.slice(0, 13);
}

export function readableToolContent(content: string): string {
  try {
    const parsed: unknown = JSON.parse(content);
    return typeof parsed === "object" && parsed !== null
      ? JSON.stringify(parsed, null, 2)
      : content;
  } catch {
    return content;
  }
}
