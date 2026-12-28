export type AsofMode = "latest" | "pit";

export function resolveAsofValue(
  mode: AsofMode,
  asofDate: string,
  asofTime: string,
  now: Date = new Date(),
): string {
  if (mode === "pit") {
    return `${asofDate}T${asofTime}:00+08:00`;
  }
  return now.toISOString();
}
