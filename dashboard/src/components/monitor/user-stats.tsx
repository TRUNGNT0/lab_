"use client";

import { useMemo, useState } from "react";
import { BarChart3 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { classify, type LogRow, type User, type UserStats } from "@/lib/types";
import { usePoll } from "@/lib/usePoll";
import { cn } from "@/lib/utils";

import { OutcomePill } from "./status";

type Range = "all" | "today" | "yesterday" | "3d" | "7d" | "month";

const RANGES: { value: Range; label: string }[] = [
  { value: "all", label: "Tất cả" },
  { value: "today", label: "Hôm nay" },
  { value: "yesterday", label: "Hôm qua" },
  { value: "3d", label: "3 ngày" },
  { value: "7d", label: "7 ngày" },
  { value: "month", label: "Tháng này" },
];

const NUMBER_COLUMNS = ["Lượt quét", "Đạt", "Thiếu bảo hộ", "Thiếu mũ", "Thiếu áo", "Từ chối"];

/** Local date as YYYY-MM-DD, matching the Pi's local-time log timestamps. */
function daysAgo(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() - days);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** Inclusive [from, to] dates; null = unbounded. "3 days" = today and the 2 days before. */
function rangeDates(range: Range): { from: string | null; to: string | null } {
  const today = daysAgo(0);
  switch (range) {
    case "today":
      return { from: today, to: today };
    case "yesterday":
      return { from: daysAgo(1), to: daysAgo(1) };
    case "3d":
      return { from: daysAgo(2), to: today };
    case "7d":
      return { from: daysAgo(6), to: today };
    case "month":
      return { from: `${today.slice(0, 7)}-01`, to: today };
    default:
      return { from: null, to: null };
  }
}

/**
 * Fallback for a Pi running an older preview_server.py without /api/stats:
 * same counting as read_user_stats(), but only over the latest log rows.
 */
function statsFromLogs(logs: LogRow[], users: User[], from: string | null, to: string | null): UserStats[] {
  const byName = new Map<string, UserStats>();
  const entry = (name: string) => {
    let item = byName.get(name);
    if (!item) {
      item = {
        name,
        student_id: null,
        registered: false,
        total: 0,
        granted: 0,
        ppe_missing: 0,
        missing_helmet: 0,
        missing_vest: 0,
        denied: 0,
        last_seen: null,
        last_status: null,
      };
      byName.set(name, item);
    }
    return item;
  };
  for (const user of users) Object.assign(entry(user.name), { student_id: user.student_id, registered: true });
  for (const row of logs) {
    const timestamp = row.timestamp ?? "";
    const date = timestamp.slice(0, 10);
    if ((from && date < from) || (to && date > to)) continue;
    const detail = (row.detail ?? "").toUpperCase();
    const outcome = classify(row.status, detail);
    const item = entry((row.name ?? "").trim() || "Unknown");
    item.total += 1;
    item[outcome] += 1;
    if (outcome === "ppe_missing") {
      if (detail.includes("HELMET")) item.missing_helmet += 1;
      if (detail.includes("VEST")) item.missing_vest += 1;
    }
    if (item.last_seen === null || timestamp > item.last_seen) {
      item.last_seen = timestamp;
      item.last_status = outcome;
    }
  }
  return [...byName.values()].sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
}

/** Stacked bar: green = granted, amber = PPE missing, red = denied. */
function OutcomeBar({ row }: { row: UserStats }) {
  if (row.total === 0) return <div className="h-2 w-full rounded-full bg-muted" />;
  const pct = (n: number) => `${(n / row.total) * 100}%`;
  return (
    <div
      className="flex h-2 w-full gap-px overflow-hidden rounded-full bg-muted"
      title={`${row.granted} được vào · ${row.ppe_missing} thiếu bảo hộ · ${row.denied} từ chối`}
    >
      {row.granted > 0 && <div className="bg-emerald-500" style={{ width: pct(row.granted) }} />}
      {row.ppe_missing > 0 && <div className="bg-amber-400" style={{ width: pct(row.ppe_missing) }} />}
      {row.denied > 0 && <div className="bg-red-500" style={{ width: pct(row.denied) }} />}
    </div>
  );
}

function NumberCell({ value, className }: { value: number; className?: string }) {
  return (
    <TableCell className={cn("text-center tabular-nums", value > 0 ? cn("font-medium", className) : "text-muted-foreground")}>
      {value}
    </TableCell>
  );
}

export function UserStatsCard({ base }: { base: string | null }) {
  const [range, setRange] = useState<Range>("all");
  const { from, to } = rangeDates(range);
  const params = new URLSearchParams();
  if (from) params.set("from", from);
  if (to) params.set("to", to);
  const query = params.toString();
  const stats = usePoll<UserStats[]>(base && `${base}/api/stats${query ? `?${query}` : ""}`, 5000);

  // Older Pi code has no /api/stats: count from the latest 1000 log rows instead.
  const fallback = !stats.data && stats.error !== null;
  const logs = usePoll<LogRow[]>(fallback && base ? `${base}/api/logs?limit=1000` : null, 5000);
  const users = usePoll<User[]>(fallback && base ? `${base}/api/users` : null, 10000);
  const fallbackRows = useMemo(
    () => (logs.data ? statsFromLogs(logs.data, users.data ?? [], from, to) : null),
    [logs.data, users.data, from, to],
  );

  const data = stats.data ?? fallbackRows;
  const rows = data ?? [];
  const totalScans = rows.reduce((sum, row) => sum + row.total, 0);
  const period = from === to ? from : from ? `${from} → ${to}` : null;

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 space-y-0 p-4 pb-3">
        <CardTitle className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
          <BarChart3 className="h-4 w-4 text-sky-500" />
          Lượt quét theo người
          <span className="text-xs font-normal text-muted-foreground">
            · {totalScans} lượt{period && ` · ${period}`}
          </span>
          {!stats.data && fallbackRows && (
            <span className="text-xs font-normal text-amber-600" title={`/api/stats unavailable (${stats.error}); update preview_server.py on the Pi`}>
              · chỉ tính 1000 dòng log gần nhất
            </span>
          )}
        </CardTitle>
        <div className="flex flex-wrap gap-1" role="group" aria-label="Khoảng thời gian">
          {RANGES.map(({ value, label }) => (
            <Button
              key={value}
              size="sm"
              variant={range === value ? "secondary" : "ghost"}
              className="h-7 px-2.5 text-xs"
              aria-pressed={range === value}
              onClick={() => setRange(value)}
            >
              {label}
            </Button>
          ))}
        </div>
      </CardHeader>
      <CardContent className="p-4 pt-0">
        <div className="app-scrollbar max-h-96 overflow-auto rounded-lg border">
          <Table className="min-w-[900px] table-fixed">
            <colgroup>
              <col />
              {NUMBER_COLUMNS.map((label) => (
                <col key={label} className="w-24" />
              ))}
              <col className="w-44" />
              <col className="w-48" />
            </colgroup>
            <TableHeader>
              <TableRow>
                <TableHead>Người dùng</TableHead>
                {NUMBER_COLUMNS.map((label) => (
                  <TableHead key={label} className="text-center">
                    {label}
                  </TableHead>
                ))}
                <TableHead>Tỉ lệ đạt</TableHead>
                <TableHead>Lần quét cuối</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => {
                const rate = row.total ? Math.round((row.granted / row.total) * 100) : null;
                return (
                  <TableRow key={row.name}>
                    <TableCell>
                      <div className="truncate font-medium">{row.name}</div>
                      <div className="truncate font-mono text-xs text-muted-foreground">
                        {row.student_id ?? (row.registered ? "-" : "chưa đăng ký")}
                      </div>
                    </TableCell>
                    <NumberCell value={row.total} className="font-semibold text-foreground" />
                    <NumberCell value={row.granted} className="text-emerald-600" />
                    <NumberCell value={row.ppe_missing} className="text-amber-600" />
                    <NumberCell value={row.missing_helmet} className="text-amber-600" />
                    <NumberCell value={row.missing_vest} className="text-amber-600" />
                    <NumberCell value={row.denied} className="text-red-600" />
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <OutcomeBar row={row} />
                        <span className="w-10 shrink-0 text-right font-mono text-xs tabular-nums">
                          {rate === null ? "-" : `${rate}%`}
                        </span>
                      </div>
                    </TableCell>
                    <TableCell>
                      {row.last_seen && row.last_status ? (
                        <div className="flex flex-col items-start gap-0.5">
                          <OutcomePill outcome={row.last_status} />
                          <span className="font-mono text-xs text-muted-foreground">{row.last_seen.replace("T", " ")}</span>
                        </div>
                      ) : (
                        <span className="text-xs text-muted-foreground">Chưa quét</span>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
              {data && rows.length === 0 && (
                <TableRow>
                  <TableCell colSpan={9} className="py-8 text-center text-muted-foreground">
                    Không có lượt quét trong khoảng này.
                  </TableCell>
                </TableRow>
              )}
              {!data && (
                <TableRow>
                  <TableCell colSpan={9} className="py-8 text-center text-muted-foreground">
                    {logs.error ? `Không tải được thống kê (${logs.error}).` : "Đang tải…"}
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
      </CardContent>
    </Card>
  );
}
