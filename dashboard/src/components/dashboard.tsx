"use client";

import { useMemo, useState } from "react";
import { HardHat, Plug, RefreshCw, ScrollText, ShieldCheck, Users } from "lucide-react";

import { CameraCard, BuzzerCard, LcdCard, LedsCard, ServoCard } from "@/components/monitor/device-cards";
import { RegisterFaceButton } from "@/components/monitor/register-face";
import { OUTCOME, OutcomePill, PhasePill, StatusPill, formatAgo, formatUptime } from "@/components/monitor/status";
import { UserStatsCard } from "@/components/monitor/user-stats";
import { ThemeSwitcher } from "@/components/theme-switcher";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { classify, type LogRow, type Outcome, type PiStatus, type User } from "@/lib/types";
import { useNow, usePoll } from "@/lib/usePoll";
import { cn } from "@/lib/utils";

const STORAGE_KEY = "pi-dashboard-url";
const OFFLINE_AFTER_MS = 3000;

/**
 * NEXT_PUBLIC_PI_URL if set; otherwise, when the dashboard is served by the Pi
 * itself (safegate-dashboard.service), the API on the same host at port 8080.
 */
function defaultUrl(): string {
  if (process.env.NEXT_PUBLIC_PI_URL) return process.env.NEXT_PUBLIC_PI_URL;
  const { hostname } = window.location;
  if (hostname && hostname !== "localhost" && hostname !== "127.0.0.1") return `http://${hostname}:8080`;
  return "http://raspberrypi.local:8080";
}

function loadUrl(): string {
  try {
    return localStorage.getItem(STORAGE_KEY) || defaultUrl();
  } catch {
    return defaultUrl();
  }
}

/** OTA admin page (ota_server.py, port 8888) on the same host as the Pi API. */
function otaUrl(base: string | null): string | null {
  if (!base) return null;
  try {
    const url = new URL(base);
    url.port = "8888";
    return url.origin;
  } catch {
    return null;
  }
}

/** Local date as YYYY-MM-DD: the Pi logs local time, toISOString() would be UTC. */
function localDay(date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function normalizeUrl(value: string): string {
  const trimmed = value.trim().replace(/\/+$/, "");
  if (!trimmed) return "";
  return /^https?:\/\//i.test(trimmed) ? trimmed : `http://${trimmed}`;
}

function PiUrlForm({ initial, onSubmit }: { initial: string; onSubmit: (url: string) => void }) {
  const [draft, setDraft] = useState(initial);
  return (
    <form
      className="flex w-full items-center gap-2 sm:w-auto"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit(normalizeUrl(draft));
      }}
    >
      <Input
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        placeholder="http://192.168.1.50:8080"
        aria-label="Địa chỉ Raspberry Pi"
        className="h-8 font-mono text-xs sm:w-64"
      />
      <Button type="submit" size="sm">
        <Plug />
        Kết nối
      </Button>
    </form>
  );
}

const KPI_COLOR: Record<Outcome, string> = {
  granted: "text-emerald-600",
  ppe_missing: "text-amber-600",
  denied: "text-red-600",
};

function KpiCard({ outcome, session, today }: { outcome: Outcome; session: number; today: number }) {
  const { label, icon: Icon } = OUTCOME[outcome];
  return (
    <Card>
      <CardContent className="p-4">
        <div className="flex items-center justify-between text-sm text-muted-foreground">
          {label}
          <Icon className={cn("h-4 w-4", KPI_COLOR[outcome])} />
        </div>
        <div className="text-3xl font-semibold">{session}</div>
        <div className="text-xs text-muted-foreground">
          từ lúc khởi động · <span className={KPI_COLOR[outcome]}>{today} hôm nay</span>
        </div>
      </CardContent>
    </Card>
  );
}

function Check({ value, label }: { value: boolean | null; label: string }) {
  if (value === null) return <StatusPill tone="idle">{label}: -</StatusPill>;
  return <StatusPill tone={value ? "ok" : "bad"}>{label}: {value ? "Có" : "Không"}</StatusPill>;
}

export default function Dashboard() {
  const [piUrl, setPiUrl] = useState(loadUrl);
  const changeUrl = (url: string) => {
    setPiUrl(url);
    try {
      localStorage.setItem(STORAGE_KEY, url);
    } catch {
      /* storage unavailable: keep for this session only */
    }
  };

  const base = piUrl || null;
  const ota = otaUrl(base);
  const status = usePoll<PiStatus>(base && `${base}/api/status`, 500);
  const logs = usePoll<LogRow[]>(base && `${base}/api/logs?limit=100`, 3000);
  // Bumped after a registration so the user list reloads right away.
  const [usersKey, setUsersKey] = useState(0);
  const users = usePoll<User[]>(base && `${base}/api/users?r=${usersKey}`, 10000);
  const now = useNow(1000);
  const connected = status.lastOk !== null && now - status.lastOk < OFFLINE_AFTER_MS;

  // Reload the MJPEG stream each time the connection comes back.
  const [streamKey, setStreamKey] = useState(0);
  const [wasConnected, setWasConnected] = useState(connected);
  if (connected !== wasConnected) {
    setWasConnected(connected);
    if (connected) setStreamKey((key) => key + 1);
  }

  const s = status.data;
  const d = s?.devices;
  const event = s?.last_event ?? null;

  const today = useMemo(() => {
    const day = localDay();
    const counts: Record<Outcome, number> = { granted: 0, ppe_missing: 0, denied: 0 };
    for (const row of logs.data ?? []) {
      if (row.timestamp?.startsWith(day)) counts[classify(row.status, row.detail)] += 1;
    }
    return counts;
  }, [logs.data]);

  return (
    <div className="min-h-screen bg-background">
      <header className="sticky top-0 z-40 border-b bg-background">
        <div className="flex min-h-14 flex-wrap items-center justify-between gap-3 px-3 py-2 sm:px-4 lg:px-6">
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <ShieldCheck className="h-5 w-5 shrink-0 text-sky-500" />
            <div className="min-w-0">
              <h1 className="truncate text-base font-semibold tracking-tight sm:text-lg">{s?.system.title ?? "Safety Access"} – Giám sát</h1>
              <p className="hidden truncate text-xs text-muted-foreground sm:block">
                Kiểm soát ra vào bằng khuôn mặt + đồ bảo hộ · camera, LCD, đèn LED, 2 servo và còi
              </p>
            </div>
          </div>
          <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
            <PiUrlForm key={piUrl} initial={piUrl} onSubmit={changeUrl} />
            <RegisterFaceButton base={base} onRegistered={() => setUsersKey((key) => key + 1)} />
            {ota && (
              <Button asChild size="sm" variant="outline" title="Trang cập nhật OTA (port 8888)">
                <a href={ota} target="_blank" rel="noreferrer">
                  <RefreshCw />
                  OTA
                </a>
              </Button>
            )}
            <ThemeSwitcher />
          </div>
        </div>
      </header>

      <main className="space-y-4 p-4 lg:px-6">
        <div className="flex flex-wrap items-center gap-2">
          {connected ? (
            <span className="rounded-full border border-emerald-500 px-3 py-1 text-xs font-medium text-emerald-600">● Đã kết nối</span>
          ) : (
            <span className="rounded-full border border-red-500 px-3 py-1 text-xs font-medium text-red-600">
              ● {status.lastOk ? "Mất kết nối" : "Đang kết nối…"}
              {status.error && ` (${status.error})`}
            </span>
          )}
          {s && <PhasePill phase={s.system.phase} />}
          {s?.system.hardware_mock && <StatusPill tone="warn">GPIO giả lập</StatusPill>}
          {s && <span className="text-xs text-muted-foreground">Đã chạy {formatUptime(s.system.uptime_s)}</span>}
        </div>

        {!connected && (
          <p className="rounded-lg border border-red-200 bg-red-50 px-4 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-300">
            {status.lastOk
              ? "Mất kết nối tới Raspberry Pi. Số liệu bên dưới là lần nhận cuối cùng."
              : `Không kết nối được ${piUrl || "Raspberry Pi"}. Kiểm tra địa chỉ và main.py đã chạy chưa.`}
          </p>
        )}

        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <KpiCard outcome="granted" session={s?.counters.granted ?? 0} today={today.granted} />
          <KpiCard outcome="ppe_missing" session={s?.counters.ppe_missing ?? 0} today={today.ppe_missing} />
          <KpiCard outcome="denied" session={s?.counters.denied ?? 0} today={today.denied} />
          <Card>
            <CardContent className="p-4">
              <div className="flex items-center justify-between text-sm text-muted-foreground">
                Người dùng đã đăng ký
                <Users className="h-4 w-4 text-sky-500" />
              </div>
              <div className="text-3xl font-semibold">{users.data?.length ?? s?.system.users ?? "-"}</div>
              <div className="text-xs text-muted-foreground">hồ sơ khuôn mặt trong users.db</div>
            </CardContent>
          </Card>
        </div>

        <div className="grid gap-4 lg:grid-cols-3">
          <div className="flex flex-col gap-4 lg:col-span-2">
            <CameraCard
              camera={d?.camera}
              serverTime={s?.server_time}
              streamUrl={base ? `${base}/stream.mjpg?k=${streamKey}` : null}
            />
            <Card className="flex-1">
              <CardHeader className="flex flex-row items-center justify-between gap-2 space-y-0 p-4 pb-3">
                <CardTitle className="flex items-center gap-2 text-sm">
                  <HardHat className="h-4 w-4 text-sky-500" />
                  Kết quả gần nhất
                </CardTitle>
                {event && <OutcomePill outcome={classify(event.status, event.detail)} />}
              </CardHeader>
              <CardContent className="p-4 pt-0">
                {event ? (
                  <div className="space-y-2">
                    <div className="text-2xl font-semibold">{event.name}</div>
                    <div className="flex flex-wrap gap-1.5">
                      <Check value={event.helmet} label="Mũ" />
                      <Check value={event.vest} label="Áo" />
                      <StatusPill tone="info">Điểm {event.score.toFixed(2)}</StatusPill>
                    </div>
                    <div className="text-xs text-muted-foreground">
                      {new Date(event.timestamp).toLocaleTimeString()} · {event.detail || "-"}
                    </div>
                  </div>
                ) : (
                  <p className="text-sm text-muted-foreground">Chưa có lượt quét nào.</p>
                )}
              </CardContent>
            </Card>
          </div>
          <div className="flex flex-col gap-4">
            <LcdCard lcd={d?.lcd} />
            <LedsCard green={d?.green_led} yellow={d?.yellow_led} red={d?.red_led} />
            <ServoCard left={d?.servo_left} right={d?.servo_right} />
            <BuzzerCard buzzer={d?.buzzer} />
          </div>
        </div>

        <UserStatsCard base={base} />

        <div className="grid gap-4 lg:grid-cols-3">
          <Card className="lg:col-span-2">
            <CardHeader className="flex flex-row items-center justify-between gap-2 space-y-0 p-4 pb-3">
              <CardTitle className="flex items-center gap-2 text-sm">
                <ScrollText className="h-4 w-4 text-sky-500" />
                Nhật ký ra vào
              </CardTitle>
              <span className="text-xs text-muted-foreground">{logs.data?.length ?? 0} dòng mới nhất</span>
            </CardHeader>
            <CardContent className="p-4 pt-0">
              <div className="app-scrollbar max-h-96 overflow-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Thời gian</TableHead>
                      <TableHead>Kết quả</TableHead>
                      <TableHead>Tên</TableHead>
                      <TableHead className="text-right">Điểm</TableHead>
                      <TableHead>Chi tiết</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(logs.data ?? []).map((row, i) => (
                      <TableRow key={`${row.timestamp}-${i}`}>
                        <TableCell className="whitespace-nowrap font-mono text-xs text-muted-foreground">{row.timestamp?.replace("T", " ") ?? "-"}</TableCell>
                        <TableCell>
                          <OutcomePill outcome={classify(row.status, row.detail)} />
                        </TableCell>
                        <TableCell className="font-medium">{row.name}</TableCell>
                        <TableCell className="text-right font-mono text-xs">{Number(row.score).toFixed(2)}</TableCell>
                        <TableCell className="text-xs text-muted-foreground">{row.detail}</TableCell>
                      </TableRow>
                    ))}
                    {logs.data?.length === 0 && (
                      <TableRow>
                        <TableCell colSpan={5} className="py-8 text-center text-muted-foreground">
                          Chưa có nhật ký.
                        </TableCell>
                      </TableRow>
                    )}
                  </TableBody>
                </Table>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="flex flex-row items-center justify-between gap-2 space-y-0 p-4 pb-3">
              <CardTitle className="flex items-center gap-2 text-sm">
                <Users className="h-4 w-4 text-sky-500" />
                Người dùng đã đăng ký
              </CardTitle>
              <span className="text-xs text-muted-foreground">{users.data?.length ?? 0}</span>
            </CardHeader>
            <CardContent className="p-4 pt-0">
              <div className="app-scrollbar max-h-96 overflow-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Tên</TableHead>
                      <TableHead>Mã SV</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(users.data ?? []).map((user) => (
                      <TableRow key={user.id}>
                        <TableCell className="font-medium">{user.name}</TableCell>
                        <TableCell className="font-mono text-xs text-muted-foreground">{user.student_id}</TableCell>
                      </TableRow>
                    ))}
                    {users.data?.length === 0 && (
                      <TableRow>
                        <TableCell colSpan={2} className="py-8 text-center text-muted-foreground">
                          Chưa có ai. Bấm <span className="font-medium">Đăng ký khuôn mặt</span> ở trên cùng hoặc chạy{" "}
                          <code className="font-mono">register_user.py</code> trên Pi.
                        </TableCell>
                      </TableRow>
                    )}
                  </TableBody>
                </Table>
              </div>
            </CardContent>
          </Card>
        </div>

        <p className="text-center text-xs text-muted-foreground">
          Đang lấy dữ liệu từ {piUrl || "-"} · trạng thái mỗi 0,5 s
          {status.lastOk && ` · cập nhật ${formatAgo((now - status.lastOk) / 1000)}`}
        </p>
      </main>
    </div>
  );
}
