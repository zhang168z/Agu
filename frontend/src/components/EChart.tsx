import { useEffect, useRef, type CSSProperties } from "react";
import * as echarts from "echarts";
import type { ECharts, EChartsOption } from "echarts";

export function EChart({
  option,
  style,
  className,
  notMerge = false,
  onChartReady,
}: {
  option: EChartsOption;
  style?: CSSProperties;
  className?: string;
  notMerge?: boolean;
  onChartReady?: (instance: ECharts) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const instanceRef = useRef<ECharts | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const chart = echarts.init(el);
    instanceRef.current = chart;
    onChartReady?.(chart);

    const observer = new ResizeObserver(() => {
      if (!chart.isDisposed()) chart.resize();
    });
    observer.observe(el);

    return () => {
      observer.disconnect();
      chart.dispose();
      instanceRef.current = null;
    };
  }, [onChartReady]);

  useEffect(() => {
    const chart = instanceRef.current;
    if (!chart || chart.isDisposed()) return;
    chart.setOption(option, { notMerge });
  }, [option, notMerge]);

  return <div ref={containerRef} style={{ height: 300, width: "100%", ...style }} className={className} />;
}
