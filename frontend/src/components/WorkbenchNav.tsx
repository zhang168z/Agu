export type WorkbenchModule =
  | "overview"
  | "screening"
  | "stock"
  | "playbook_paper"
  | "backtest_patterns"
  | "ai_ops";

interface NavItem {
  id: WorkbenchModule;
  label: string;
  subtitle: string;
}

export const WORKBENCH_MODULES: NavItem[] = [
  { id: "overview", label: "盘面复盘", subtitle: "情绪温度计 · 指数 · 主线梯队" },
  { id: "screening", label: "选股与自选池", subtitle: "扫描排雷 · 分层自选池" },
  { id: "stock", label: "个股工作台", subtitle: "K 线 · 支撑压力 · 基本面" },
  { id: "playbook_paper", label: "盘前剧本与模拟盘", subtitle: "If-Then · R 倍数 · T+1" },
  { id: "backtest_patterns", label: "策略回测与样本库", subtitle: "Walk-forward · 图形库" },
  { id: "ai_ops", label: "AI 研报与数据运维", subtitle: "研报归档 · SQLite/同步" },
];

export function WorkbenchNav({
  active,
  onSelect,
  activeInstrument,
}: {
  active: WorkbenchModule;
  onSelect: (module: WorkbenchModule) => void;
  activeInstrument: string;
}) {
  return (
    <nav className="workbench-nav" aria-label="Agu 工作台模块导航">
      <div className="workbench-nav-header">
        <span className="eyebrow">WORKFLOW</span>
        <strong>{activeInstrument || "未选定标的"}</strong>
      </div>
      <div className="workbench-nav-list">
        {WORKBENCH_MODULES.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`workbench-nav-item ${active === item.id ? "active" : ""}`}
            onClick={() => onSelect(item.id)}
          >
            <span className="nav-label">{item.label}</span>
            <small className="nav-sub">{item.subtitle}</small>
          </button>
        ))}
      </div>
    </nav>
  );
}
