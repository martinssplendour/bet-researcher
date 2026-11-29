"use client";

import { useEffect, useRef } from "react";

import type { ScorelineForecast } from "@/lib/types";

export function ScorelineChart({ scorelines }: { scorelines: ScorelineForecast[] }) {
  const container = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!container.current) return;
    let disposed = false;
    let cleanup = () => undefined;

    void import("echarts").then((echarts) => {
      if (disposed || !container.current) return;
      const chart = echarts.init(container.current, undefined, { renderer: "svg" });
      chart.setOption({
        animationDuration: 450,
        grid: { left: 8, right: 8, top: 12, bottom: 22, containLabel: true },
        tooltip: {
          trigger: "axis",
          valueFormatter: (value: unknown) => `${Number(value).toFixed(1)}%`,
        },
        xAxis: {
          type: "category",
          data: scorelines.map((item) => `${item.home_goals}–${item.away_goals}`),
          axisTick: { show: false },
          axisLine: { lineStyle: { color: "#cbd5d1" } },
          axisLabel: { color: "#53645e", fontSize: 12 },
        },
        yAxis: { type: "value", show: false, max: 30 },
        series: [
          {
            type: "bar",
            data: scorelines.map((item) => Number((item.probability * 100).toFixed(1))),
            barMaxWidth: 34,
            itemStyle: { color: "#0d7b68", borderRadius: [3, 3, 0, 0] },
            label: {
              show: true,
              position: "top",
              formatter: "{c}%",
              color: "#24352f",
              fontSize: 11,
            },
          },
        ],
      });
      const observer = new ResizeObserver(() => chart.resize());
      observer.observe(container.current);
      cleanup = () => {
        observer.disconnect();
        chart.dispose();
      };
    });

    return () => {
      disposed = true;
      cleanup();
    };
  }, [scorelines]);

  return (
    <div
      ref={container}
      className="scoreline-chart"
      role="img"
      aria-label={scorelines
        .map(
          (item) =>
            `${item.home_goals} to ${item.away_goals}: ${(item.probability * 100).toFixed(1)} percent`,
        )
        .join(", ")}
    />
  );
}
