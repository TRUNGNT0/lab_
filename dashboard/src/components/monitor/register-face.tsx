"use client";

import { useEffect, useRef, useState } from "react";
import { Camera, CheckCircle2, Loader2, ScanFace, UserPlus, X, XCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/** Frames captured from the laptop webcam and sent to the Pi. */
const CAPTURE_COUNT = 15;
const CAPTURE_INTERVAL_MS = 200;
const CAPTURE_WIDTH = 640;

type Phase = "idle" | "starting" | "ready" | "capturing" | "uploading" | "done" | "error";

interface RegisterResponse {
  ok: boolean;
  error?: string;
  name?: string;
  student_id?: string;
  valid?: number;
  total?: number;
  statuses?: Record<string, number>;
}

const STATUS_LABEL: Record<string, string> = {
  OK: "đạt",
  NO_FACE: "không thấy mặt",
  MULTIPLE_FACES: "nhiều khuôn mặt",
  BAD_IMAGE: "ảnh lỗi",
};

function describeStatuses(statuses?: Record<string, number>): string {
  if (!statuses) return "";
  return Object.entries(statuses)
    .map(([key, count]) => `${STATUS_LABEL[key] ?? key}: ${count}`)
    .join(" · ");
}

function cameraUnavailableReason(): string | null {
  if (typeof window === "undefined") return null;
  if (!window.isSecureContext) {
    return (
      `Trình duyệt chỉ cho dùng webcam trên trang https:// hoặc http://localhost, nhưng trang này là ${window.location.origin}. ` +
      "Hãy chạy dashboard trên laptop (cd dashboard && npm run dev, rồi mở http://localhost:3000), " +
      `hoặc trong Chrome thêm ${window.location.origin} vào chrome://flags/#unsafely-treat-insecure-origin-as-secure.`
    );
  }
  if (!navigator.mediaDevices?.getUserMedia) return "Trình duyệt này không hỗ trợ webcam (getUserMedia).";
  return null;
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function RegisterFaceDialog({ base, onClose, onRegistered }: { base: string; onClose: () => void; onRegistered: () => void }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const cancelledRef = useRef(false);

  const [studentId, setStudentId] = useState("");
  const [name, setName] = useState("");
  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState(0);
  const [message, setMessage] = useState<string | null>(null);
  const [detail, setDetail] = useState<string | null>(null);

  const stopCamera = () => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
  };

  const startCamera = async () => {
    const reason = cameraUnavailableReason();
    if (reason) {
      setPhase("error");
      setMessage(reason);
      return;
    }
    setPhase("starting");
    setMessage(null);
    setDetail(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" },
        audio: false,
      });
      if (cancelledRef.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play().catch(() => undefined);
      }
      setPhase("ready");
    } catch (error) {
      setPhase("error");
      const text = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
      setMessage(`Không mở được webcam (${text}). Cho phép trình duyệt dùng camera rồi thử lại.`);
    }
  };

  // Open the webcam as soon as the dialog opens; release it when it closes.
  useEffect(() => {
    cancelledRef.current = false;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- starting an external resource
    startCamera();
    return () => {
      cancelledRef.current = true;
      stopCamera();
    };
  }, []);

  const captureFrame = (canvas: HTMLCanvasElement): string | null => {
    const video = videoRef.current;
    if (!video || !video.videoWidth) return null;
    const scale = Math.min(1, CAPTURE_WIDTH / video.videoWidth);
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    canvas.getContext("2d")?.drawImage(video, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.9);
  };

  const scan = async () => {
    if (!studentId.trim() || !name.trim()) {
      setMessage("Nhập mã sinh viên và họ tên trước.");
      return;
    }
    setPhase("capturing");
    setMessage(null);
    setDetail(null);
    setProgress(0);

    const canvas = document.createElement("canvas");
    const images: string[] = [];
    for (let i = 0; i < CAPTURE_COUNT; i++) {
      if (cancelledRef.current) return;
      const frame = captureFrame(canvas);
      if (frame) images.push(frame);
      setProgress(i + 1);
      await sleep(CAPTURE_INTERVAL_MS);
    }
    if (images.length === 0) {
      setPhase("error");
      setMessage("Không chụp được khung hình nào từ webcam.");
      return;
    }

    setPhase("uploading");
    try {
      const response = await fetch(`${base}/api/register`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ student_id: studentId.trim(), name: name.trim(), images }),
      });
      const result = (await response.json().catch(() => ({ ok: false, error: `HTTP ${response.status}` }))) as RegisterResponse;
      if (cancelledRef.current) return;
      if (response.ok && result.ok) {
        setPhase("done");
        setMessage(`Đã đăng ký ${result.name} (${result.student_id}).`);
        setDetail(`Dùng ${result.valid}/${result.total} khung hình · ${describeStatuses(result.statuses)}`);
        stopCamera();
        onRegistered();
      } else {
        setPhase("ready");
        setMessage(result.error ?? `HTTP ${response.status}`);
        setDetail(describeStatuses(result.statuses) || null);
      }
    } catch (error) {
      if (cancelledRef.current) return;
      setPhase("ready");
      const text = error instanceof Error ? error.message : String(error);
      setMessage(`Không kết nối được Pi (${text}). Kiểm tra main.py đang chạy bản preview_server.py mới.`);
    }
  };

  const busy = phase === "capturing" || phase === "uploading";
  const cameraLive = phase === "ready" || busy;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" role="dialog" aria-modal="true">
      <div className="w-full max-w-lg rounded-xl border bg-background shadow-xl">
        <div className="flex items-center justify-between border-b px-4 py-3">
          <h2 className="flex items-center gap-2 text-sm font-semibold">
            <ScanFace className="h-4 w-4 text-sky-500" />
            Đăng ký khuôn mặt (webcam laptop)
          </h2>
          <Button variant="ghost" size="icon-sm" onClick={onClose} disabled={phase === "uploading"} aria-label="Đóng">
            <X />
          </Button>
        </div>

        <div className="space-y-3 p-4">
          <div className="grid grid-cols-2 gap-2">
            <Input
              value={studentId}
              onChange={(event) => setStudentId(event.target.value)}
              placeholder="Mã sinh viên"
              aria-label="Mã sinh viên"
              disabled={busy || phase === "done"}
            />
            <Input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Họ tên"
              aria-label="Họ tên"
              disabled={busy || phase === "done"}
            />
          </div>

          <div className="relative aspect-[4/3] overflow-hidden rounded-lg border bg-black">
            {/* Mirrored for a natural selfie view; captured frames are not mirrored. */}
            <video ref={videoRef} muted playsInline className="h-full w-full -scale-x-100 object-cover" />
            {!cameraLive && (
              <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 text-sm text-white/80">
                {phase === "starting" && <Loader2 className="h-6 w-6 animate-spin" />}
                {phase === "done" && <CheckCircle2 className="h-10 w-10 text-emerald-400" />}
                {phase === "error" && <XCircle className="h-10 w-10 text-red-400" />}
                {phase === "starting" && "Đang mở webcam…"}
              </div>
            )}
            {cameraLive && (
              <div className="pointer-events-none absolute inset-[18%_25%] rounded-[50%] border-2 border-dashed border-white/60" />
            )}
            {busy && (
              <div className="absolute inset-x-0 bottom-0 bg-black/60 px-3 py-2 text-xs text-white">
                {phase === "capturing" ? `Đang chụp ${progress}/${CAPTURE_COUNT} – nhìn thẳng vào camera` : "Đang gửi lên Pi…"}
                <div className="mt-1 h-1 overflow-hidden rounded bg-white/20">
                  <div className="h-full bg-sky-400 transition-all" style={{ width: `${(progress / CAPTURE_COUNT) * 100}%` }} />
                </div>
              </div>
            )}
          </div>

          <p className="text-xs text-muted-foreground">
            Chỉ một người trong khung hình, đủ sáng, nhìn thẳng vào camera. Ảnh được xử lý trên Pi ({base}).
          </p>

          {message && (
            <div
              className={
                phase === "done"
                  ? "rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-2 text-sm text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-300"
                  : "rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-300"
              }
            >
              {message}
              {detail && <div className="mt-1 text-xs opacity-80">{detail}</div>}
            </div>
          )}

          <div className="flex justify-end gap-2">
            {phase === "error" && (
              <Button variant="outline" onClick={startCamera}>
                <Camera />
                Thử lại webcam
              </Button>
            )}
            {phase === "done" ? (
              <Button onClick={onClose}>Đóng</Button>
            ) : (
              <Button onClick={scan} disabled={phase !== "ready"}>
                {busy ? <Loader2 className="animate-spin" /> : <ScanFace />}
                {busy ? "Đang quét…" : "Quét & đăng ký"}
              </Button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

/** Button that opens the laptop-webcam face registration dialog. */
export function RegisterFaceButton({ base, onRegistered }: { base: string | null; onRegistered: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setOpen(true)} disabled={!base}>
        <UserPlus />
        Đăng ký khuôn mặt
      </Button>
      {open && base && <RegisterFaceDialog base={base} onClose={() => setOpen(false)} onRegistered={onRegistered} />}
    </>
  );
}
