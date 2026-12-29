export function shanghaiToday(): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
}

export function formatNumber(value: number | null | undefined, digits = 1): string {
  return value == null
    ? "—"
    : value.toLocaleString("zh-CN", {
        maximumFractionDigits: digits,
        minimumFractionDigits: digits,
      });
}

export function monthsBefore(dateValue: string, months: number): string {
  const value = new Date(`${dateValue}T12:00:00`);
  value.setMonth(value.getMonth() - months);
  return value.toISOString().slice(0, 10);
}

export function formatPercentText(value: string | null | undefined): string {
  if (value == null) return "—";
  const number = Number(value);
  return Number.isFinite(number) ? `${number.toFixed(2)}%` : "—";
}

export function formatDecimalText(value: string | null | undefined, digits = 3): string {
  if (value == null) return "—";
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(digits) : "—";
}

export function downloadCsv(
  filename: string,
  headers: string[],
  rows: Array<Array<string | number | null | undefined>>,
): void {
  const encode = (value: string | number | null | undefined) => {
    let text = value == null ? "" : String(value);
    const numeric = typeof value === "number" || /^-?\d+(\.\d+)?$/.test(text);
    if (!numeric && /^\s*[=+\-@]/.test(text)) {
      text = `'${text}`;
    }
    return `"${text.replaceAll('"', '""')}"`;
  };
  const csv = [
    headers.map(encode).join(","),
    ...rows.map((row) => row.map(encode).join(",")),
  ].join("\r\n");
  const blob = new Blob([`\uFEFF${csv}`], {
    type: "text/csv;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function formatMoney(value: string | null | undefined): string {
  if (value == null) return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  if (Math.abs(number) >= 100_000_000) return `${(number / 100_000_000).toFixed(2)} 亿`;
  if (Math.abs(number) >= 10_000) return `${(number / 10_000).toFixed(2)} 万`;
  return number.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
}

export function fundamentalFlagLabel(flag: string): string {
  const labels: Record<string, string> = {
    non_positive_ttm_parent_profit: "TTM 归母净利润非正",
    non_positive_parent_equity: "归母权益非正",
    high_debt_to_asset_ratio: "资产负债率高于 70%",
    negative_operating_cash_flow_with_positive_profit: "盈利但经营现金流为负",
    weak_operating_cash_flow_conversion: "经营现金流/净利润低于 0.5",
    material_revenue_contraction: "TTM 营收同比下降超过 10%",
    material_profit_contraction: "TTM 归母净利润同比下降超过 10%",
    stale_financial_reports: "财报期距查询时点超过 180 天",
  };
  return labels[flag] ?? flag;
}

export function fundamentalProfileLabel(profile: string): string {
  const labels: Record<string, string> = {
    insufficient_data: "数据不足",
    stale_data: "报告过期",
    limited_data: "数据不完整",
    no_rule_flags: "未触发规则风险项",
    watch: "存在关注项",
    multiple_flags: "多项风险提示",
  };
  return labels[profile] ?? profile;
}
