import { apiClient } from "@/lib/api-client";
import { connectionStatus } from "@/lib/format";
import type { EndpointStatus } from "@/lib/types";
import { useEndpoints } from "@/lib/useEndpoints";
import { useEffect, useMemo, useState } from "react";

export type MetricKey = "cpu" | "memory" | "disk";

export interface HistoryPoint {
  time: string;
  [hostname: string]: string | number | null;
}

export interface TrendPoint {
  time: string;
  value: number | null;
}

export interface LiveAlert {
  id: string;
  hostname: string;
  mac: string;
  metric: MetricKey;
  value: number;
  threshold: number;
}

export interface UseLiveMetricsOptions {
  simulateFailure?: boolean;
}

type EndpointHistory = Awaited<ReturnType<typeof apiClient.getHealthHistory>>["endpoints"];
type Sample = EndpointHistory[number]["history"][number];

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const FIELDS = { cpu: "cpu_percent", memory: "memory_percent", disk: "disk_percent" } as const;
const METRICS: MetricKey[] = ["cpu", "memory", "disk"];
const THRESHOLDS = { cpu: 90, memory: 85, disk: 90 };

function mean(values: (number | null)[]): number | null {
  const available = values.filter((value): value is number => value != null);
  return available.length
    ? Math.round(available.reduce((sum, value) => sum + value, 0) / available.length)
    : null;
}

function timeLabel(bucket: number) {
  return new Date(bucket).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function groupSamples(history: Sample[], interval: number) {
  const buckets = new Map<number, Sample[]>();
  for (const sample of history) {
    const timestamp = Date.parse(sample.timestamp);
    if (!Number.isFinite(timestamp)) continue;
    const bucket = Math.floor(timestamp / interval) * interval;
    const list = buckets.get(bucket) ?? [];
    list.push(sample);
    buckets.set(bucket, list);
  }
  return buckets;
}

function metricRecord<T>(collect: (metric: MetricKey) => T): Record<MetricKey, T> {
  return { cpu: collect("cpu"), memory: collect("memory"), disk: collect("disk") };
}

export function useLiveMetrics(options: UseLiveMetricsOptions = {}) {
  const { endpoints, isRefreshing, hasLoaded, lastRefreshed, refresh, error, retry } = useEndpoints(10_000, options);
  const [recent, setRecent] = useState<EndpointHistory>([]);
  const [daily, setDaily] = useState<EndpointHistory>([]);
  const [historyError, setHistoryError] = useState(false);
  const historyRefresh = Math.floor(lastRefreshed / MINUTE);

  useEffect(() => {
    let active = true;
    if (endpoints.length) {
      Promise.all([
        apiClient.getHealthHistory({ hours: 1, limit: 120 }),
        apiClient.getHealthHistory({ hours: 24, limit: 25, interval: 3600 }),
      ]).then(([hour, day]) => {
        if (!active) return;
        setRecent(hour.endpoints ?? []);
        setDaily(day.endpoints ?? []);
        setHistoryError(false);
      }).catch(() => {
        if (!active) return;
        setRecent([]);
        setDaily([]);
        setHistoryError(true);
      });
    }
    return () => { active = false; };
  }, [endpoints.length, historyRefresh]);

  const derived = useMemo(() => {
    const averages = metricRecord((metric) => mean(endpoints.map((endpoint) => endpoint[FIELDS[metric]])));
    const topEndpoints = metricRecord((metric) => endpoints
      .flatMap((endpoint) => {
        const value = endpoint[FIELDS[metric]];
        return value === null ? [] : [{ endpoint, value }];
      })
      .sort((left, right) => right.value - left.value)
      .slice(0, 5)
      .map(({ endpoint }) => endpoint));
    const top5 = metricRecord((metric) => topEndpoints[metric].map((endpoint) => endpoint.hostname));
    const onlineCount = endpoints.filter((endpoint) => connectionStatus(endpoint.last_seen) === "online").length;
    const recentByMac = new Map(recent.map((item) => [item.mac_address, groupSamples(item.history, 5 * MINUTE)]));
    const recentBuckets = Array.from(new Set(
      Array.from(recentByMac.values()).flatMap((buckets) => Array.from(buckets.keys())),
    )).sort((left, right) => left - right);
    const history60 = metricRecord((metric) => recentBuckets.map((bucket): HistoryPoint => {
      const point: HistoryPoint = { time: timeLabel(bucket) };
      for (const endpoint of topEndpoints[metric]) {
        const samples = recentByMac.get(endpoint.mac_address)?.get(bucket) ?? [];
        point[endpoint.hostname] = mean(samples.map((sample) => sample[FIELDS[metric]]));
      }
      return point;
    }));
    const dailyBuckets = groupSamples(daily.flatMap((item) => item.history), HOUR);
    const trend24 = metricRecord((metric) => Array.from(dailyBuckets.entries())
      .sort(([left], [right]) => left - right)
      .map(([bucket, samples]) => ({
        time: timeLabel(bucket),
        value: mean(samples.map((sample) => sample[FIELDS[metric]])),
      })));
    const alerts = endpoints.flatMap((endpoint: EndpointStatus) => METRICS.flatMap((metric): LiveAlert[] => {
      const value = endpoint[FIELDS[metric]];
      const threshold = THRESHOLDS[metric];
      return value !== null && value > threshold ? [{
        id: endpoint.mac_address + "-" + metric, hostname: endpoint.hostname,
        mac: endpoint.mac_address, metric, value, threshold,
      }] : [];
    }));
    return { averages, onlineCount, top5, history60, trend24, alerts };
  }, [endpoints, recent, daily]);

  return {
    ...derived, endpoints, onlineTrend: [] as TrendPoint[], isRefreshing, hasLoaded, lastRefreshed,
    refresh, retry, error, historyError,
  };
}
