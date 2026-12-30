export type AsofMode = "latest" | "pit";

export function resolveAsofValue(
  mode: AsofMode,
  asofDate: string,
  asofTime: string,
  now: Date = new Date(),
): string {
  if (mode === "pit") {
    const safeDate =
      asofDate.trim() ||
      new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Shanghai",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).format(now);
    const safeTime = asofTime.trim() || "15:30";
    return `${safeDate}T${safeTime}:00+08:00`;
  }
  return now.toISOString();
}
