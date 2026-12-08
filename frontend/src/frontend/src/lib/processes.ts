import type { OS, ProcessInfo } from "./types";

export function groupProcesses(processes: ProcessInfo[], os: OS) {
  const groups = new Map<string, { name: string; instances: ProcessInfo[] }>();
  for (const process of processes) {
    const rawName = process?.name?.trim();
    if (!rawName) continue;

    // Windows agents can report either the executable name or its .exe filename.
    const name = os === "Windows" ? rawName.replace(/\.exe$/i, "") || rawName : rawName;
    const key = os === "Windows" ? name.toLowerCase() : name;
    const group = groups.get(key);
    if (group) group.instances.push(process);
    else groups.set(key, { name, instances: [process] });
  }

  return Array.from(groups, ([key, group]) => {
    const cpu = sumUsage(group.instances, "cpu_percent");
    const memory = sumUsage(group.instances, "memory_mb");
    return {
      key, ...group, cpu_percent: cpu.total, memory_mb: memory.total,
      cpuPartial: cpu.partial, memoryPartial: memory.partial,
      displayName: group.instances.find((instance) => instance.display_name?.trim())?.display_name?.trim(),
    };
  });
}

function sumUsage(instances: ProcessInfo[], field: "cpu_percent" | "memory_mb") {
  let sum = 0;
  let reported = 0;
  for (const instance of instances) {
    const value = instance[field];
    if (value != null && Number.isFinite(value) && value >= 0) {
      sum += value;
      reported++;
    }
  }
  return { total: reported ? sum : null, partial: reported > 0 && reported < instances.length };
}
