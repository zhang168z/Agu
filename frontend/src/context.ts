import { createContext, useContext } from "react";
import type { MarketDataSummary } from "./api";
import type { AsofMode } from "./asof";
import type { WorkbenchModule } from "./components/WorkbenchNav";

export interface WorkbenchContextValue {
  activeModule: WorkbenchModule;
  setActiveModule: (module: WorkbenchModule) => void;
  tradeDate: string;
  setTradeDate: (date: string) => void;
  asofMode: AsofMode;
  asofDate: string;
  asofTime: string;
  indexId: string;
  resolveAsof: () => string;
  summary: MarketDataSummary | null;
  refreshSummary: () => Promise<void>;
  activeInstrument: string;
  selectInstrument: (instrumentId: string) => void;
  refreshTick: number;
}

export const WorkbenchContext = createContext<WorkbenchContextValue | null>(null);

export function useWorkbench(): WorkbenchContextValue {
  const ctx = useContext(WorkbenchContext);
  if (!ctx) {
    throw new Error("useWorkbench must be used inside WorkbenchContext.Provider");
  }
  return ctx;
}
