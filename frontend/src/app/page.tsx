"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { requestBrowserFullscreen } from "@/components/AppShell";
import { SkeletonGrid } from "@/components/Skeleton";
import {
  checkPublicFacePosition,
  getPublicImageDownloadUrl,
  getPublicImageFallbackUrl,
  getPublicImagePreviewUrl,
  publicSelectFace,
  publicSelfieSearch,
  type FacePositionResult,
  type GroupedPhotoMatch,
} from "@/lib/api";

type SelectableFace = {
  index: number;
  confidence: number;
  quality_reason: string;
  crop_data_url: string;
};

const POSITION_HINTS: Record<string, string> = {
  ok: "Face aligned — tap Capture & Search",
  no_face: "Position your face inside the circle",
  multiple_faces: "Only one face should be in the circle",
  move_closer: "Move a bit closer to the camera",
  move_back: "Move slightly back from the camera",
  center_face: "Center your face inside the circle",
  face_covered: "Keep your full face uncovered inside the circle",
  blurry: "Hold still for a clearer photo",
};

export default function UserLandingPage() {
  const [stage, setStage] = useState<
    "idle" | "camera" | "searching" | "select_face" | "completed"
  >("idle");
  const [error, setError] = useState<string | null>(null);
  const [cameraBlocked, setCameraBlocked] = useState(false);
  const [facePos, setFacePos] = useState<FacePositionResult>({
    aligned: false,
    faces_detected: 0,
    reason: "no_face",
  });
  const [selectionId, setSelectionId] = useState<string | null>(null);
  const [selectableFaces, setSelectableFaces] = useState<SelectableFace[]>([]);
  const [results, setResults] = useState<GroupedPhotoMatch[]>([]);
  const [galleryInfo, setGalleryInfo] = useState<{
    folderStatus?: string;
    indexed?: number;
    total?: number;
  } | null>(null);
  const [previewIdx, setPreviewIdx] = useState<number | null>(null);
  const [downloadingId, setDownloadingId] = useState<number | null>(null);

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const nativeCameraRef = useRef<HTMLInputElement | null>(null);

  const stopCamera = useCallback(() => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => stopCamera();
  }, [stopCamera]);

  useEffect(() => {
    if (stage === "camera" && videoRef.current && streamRef.current) {
      videoRef.current.srcObject = streamRef.current;
    }
  }, [stage]);

  // Live face-position check inside the circular guide
  useEffect(() => {
    if (stage !== "camera" || cameraBlocked) return;

    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const probeCanvas = document.createElement("canvas");
    probeCanvas.width = 320;
    probeCanvas.height = 320;

    const checkFrame = async () => {
      if (cancelled) return;
      const video = videoRef.current;
      if (video && video.readyState >= 2 && video.videoWidth > 0) {
        const side = Math.min(video.videoWidth, video.videoHeight);
        const sx = (video.videoWidth - side) / 2;
        const sy = (video.videoHeight - side) / 2;
        const ctx = probeCanvas.getContext("2d");
        if (ctx) {
          ctx.drawImage(video, sx, sy, side, side, 0, 0, 320, 320);
          const blob = await new Promise<Blob | null>((resolve) =>
            probeCanvas.toBlob(resolve, "image/jpeg", 0.75)
          );
          if (blob && !cancelled) {
            try {
              const res = await checkPublicFacePosition(blob);
              if (!cancelled) setFacePos(res);
            } catch {
              // Ignore transient frame errors
            }
          }
        }
      }
      if (!cancelled) {
        timer = setTimeout(() => void checkFrame(), 400);
      }
    };

    timer = setTimeout(() => void checkFrame(), 500);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [stage, cameraBlocked]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (previewIdx === null) return;
      if (e.key === "Escape") setPreviewIdx(null);
      if (e.key === "ArrowRight") {
        setPreviewIdx((p) => (p !== null && p < results.length - 1 ? p + 1 : p));
      }
      if (e.key === "ArrowLeft") {
        setPreviewIdx((p) => (p !== null && p > 0 ? p - 1 : p));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [previewIdx, results.length]);

  const startCamera = async () => {
    requestBrowserFullscreen();
    setError(null);
    setResults([]);
    setCameraBlocked(false);
    setFacePos({ aligned: false, faces_detected: 0, reason: "no_face" });
    setStage("camera");

    if (!navigator.mediaDevices?.getUserMedia) {
      setCameraBlocked(true);
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "user" },
        audio: false,
      });
      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
      }
    } catch {
      setCameraBlocked(true);
    }
  };

  const submitSelfie = async (blob: Blob, filename: string) => {
    setError(null);
    setStage("searching");
    try {
      const res = await publicSelfieSearch(blob, filename);
      if (res.status === "select_face" && res.selection_id && res.selectable_faces) {
        setSelectionId(res.selection_id);
        setSelectableFaces(res.selectable_faces);
        setStage("select_face");
        return;
      }
      setResults(res.results);
      setGalleryInfo({
        folderStatus: res.folder_status,
        indexed: res.indexed_images,
        total: res.total_images,
      });
      setStage("completed");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Search failed.");
      setStage("idle");
    }
  };

  const handleCapture = () => {
    const video = videoRef.current;
    if (!video) return;
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth || 640;
    canvas.height = video.videoHeight || 480;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    stopCamera();
    canvas.toBlob(
      (blob) => {
        if (blob) void submitSelfie(blob, "selfie.jpg");
        else {
          setError("Failed to capture photo.");
          setStage("idle");
        }
      },
      "image/jpeg",
      0.92
    );
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    stopCamera();
    await submitSelfie(file, file.name);
  };

  const handleSelectFace = async (faceIndex: number) => {
    if (!selectionId) return;
    setError(null);
    setStage("searching");
    try {
      const res = await publicSelectFace(selectionId, faceIndex);
      setSelectionId(null);
      setSelectableFaces([]);
      setResults(res.results);
      setStage("completed");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Selection failed.");
      setStage("idle");
    }
  };

  const handleDownloadPhoto = async (
    driveImageId: number,
    driveFileId: string,
    filename: string
  ) => {
    setDownloadingId(driveImageId);
    try {
      const res = await fetch(getPublicImageDownloadUrl(driveFileId));
      if (!res.ok) {
        throw new Error(`Download failed (${res.status})`);
      }
      const blob = await res.blob();
      const blobUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = blobUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to download image.");
    } finally {
      setDownloadingId(null);
    }
  };

  const handleBack = () => {
    stopCamera();
    setError(null);
    setSelectionId(null);
    setSelectableFaces([]);
    setResults([]);
    setPreviewIdx(null);
    setStage("idle");
  };

  const previewPhoto = previewIdx !== null ? results[previewIdx] ?? null : null;
  const ringBorderClass = facePos.aligned
    ? "border-emerald-500 ring-4 ring-emerald-500/30"
    : "border-white/40";

  return (
    <div className="w-full space-y-6">
      <input
        ref={nativeCameraRef}
        type="file"
        accept="image/*"
        capture="user"
        className="hidden"
        onChange={(e) => void handleFileUpload(e)}
      />

      {stage === "idle" || stage === "camera" ? (
        <section className="flex min-h-[calc(100dvh-6.5rem)] w-full flex-col items-center justify-center rounded-2xl border border-slate-200 bg-white p-8 text-center shadow-sm sm:p-12 dark:border-zinc-800 dark:bg-zinc-900">
          <h1 className="text-3xl font-semibold tracking-tight text-slate-900 sm:text-5xl dark:text-zinc-50">
            Find Your Photos
          </h1>
          <p className="mt-3 max-w-xl text-base text-slate-600 sm:text-lg dark:text-zinc-400">
            Take a quick selfie to find all photos of you from the event gallery.
          </p>

          <div className="mt-7 flex flex-wrap items-center justify-center gap-3">
            <button
              type="button"
              onClick={() => void startCamera()}
              className="cursor-pointer rounded-xl bg-slate-900 px-6 py-3 text-sm font-semibold text-white transition hover:bg-slate-800 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200"
            >
              Take a Selfie
            </button>

            <label className="cursor-pointer rounded-xl border border-slate-300 bg-white px-5 py-3 text-sm font-medium text-slate-700 transition hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800">
              Upload Selfie
              <input
                type="file"
                accept="image/jpeg,image/png,image/webp,image/heic,image/heif"
                className="hidden"
                onChange={(e) => void handleFileUpload(e)}
              />
            </label>
          </div>

          {error ? (
            <div className="mt-5 max-w-xl break-words rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900 dark:border-rose-900/50 dark:bg-rose-950/40 dark:text-rose-200">
              {error}
            </div>
          ) : null}
        </section>
      ) : null}

      {stage === "camera" ? (
        <div className="fixed inset-0 z-40 flex flex-col items-center justify-center space-y-6 bg-zinc-950 p-6 text-zinc-50">
          {cameraBlocked ? (
            <div className="w-full max-w-sm space-y-5 text-center">
              <div className="mx-auto flex h-64 w-64 items-center justify-center rounded-full border-2 border-dashed border-zinc-700 bg-zinc-900 p-6 text-center text-xs text-zinc-300">
                Live browser camera requires HTTPS on mobile Wi-Fi. Open the page over HTTPS or tap
                &ldquo;Open Phone Camera&rdquo; below.
              </div>
              <div className="flex flex-wrap justify-center gap-3">
                <button
                  type="button"
                  onClick={() => nativeCameraRef.current?.click()}
                  className="cursor-pointer rounded-xl bg-zinc-100 px-5 py-2.5 text-sm font-semibold text-zinc-900"
                >
                  Open Phone Camera
                </button>
                <button
                  type="button"
                  onClick={() => {
                    stopCamera();
                    setStage("idle");
                  }}
                  className="cursor-pointer rounded-xl border border-zinc-700 px-4 py-2.5 text-sm font-medium text-zinc-200"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <>
              <div
                className={`relative h-72 w-72 overflow-hidden rounded-full border-4 bg-black transition-all duration-200 sm:h-88 sm:w-88 ${ringBorderClass}`}
              >
                <video
                  ref={videoRef}
                  autoPlay
                  playsInline
                  muted
                  className="h-full w-full -scale-x-100 object-cover"
                />
                <div
                  className={`pointer-events-none absolute inset-5 rounded-full border-2 border-dashed transition-colors duration-200 ${
                    facePos.aligned ? "border-emerald-400/90" : "border-white/35"
                  }`}
                />
              </div>

              <div
                className={`inline-flex items-center gap-2 rounded-full border px-4 py-2 text-xs font-semibold transition-colors duration-200 ${
                  facePos.aligned
                    ? "border-emerald-700 bg-emerald-950/70 text-emerald-200"
                    : "border-zinc-700 bg-zinc-900/80 text-zinc-200"
                }`}
              >
                <span
                  className={`h-2.5 w-2.5 rounded-full ${
                    facePos.aligned ? "bg-emerald-400" : "bg-zinc-400"
                  }`}
                />
                {POSITION_HINTS[facePos.reason] || "Position your face inside the circle"}
              </div>

              <div className="flex flex-wrap justify-center gap-3">
                <button
                  type="button"
                  onClick={handleCapture}
                  className={`cursor-pointer rounded-xl px-7 py-3.5 text-sm font-semibold text-white transition ${
                    facePos.aligned
                      ? "bg-emerald-600 hover:bg-emerald-700"
                      : "bg-zinc-800 hover:bg-zinc-700"
                  }`}
                >
                  Capture &amp; Search
                </button>
                <button
                  type="button"
                  onClick={() => {
                    stopCamera();
                    setStage("idle");
                  }}
                  className="cursor-pointer rounded-xl border border-zinc-700 px-5 py-3.5 text-sm font-medium text-zinc-200 hover:bg-zinc-900"
                >
                  Cancel
                </button>
              </div>
            </>
          )}
        </div>
      ) : null}

      {stage === "searching" ? (
        <div className="space-y-4">
          <p className="text-center text-sm font-medium text-slate-600 dark:text-zinc-400">
            Searching photos...
          </p>
          <SkeletonGrid count={3} />
        </div>
      ) : null}

      {stage === "select_face" && selectableFaces.length > 1 ? (
        <section className="mx-auto max-w-2xl space-y-4 rounded-xl border border-amber-200 bg-amber-50 p-6 dark:border-amber-900/50 dark:bg-amber-950/30">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={handleBack}
              className="cursor-pointer rounded-lg border border-amber-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-amber-950 transition hover:bg-amber-100 dark:border-amber-800 dark:bg-zinc-900 dark:text-amber-100 dark:hover:bg-zinc-800"
            >
              &larr; Back
            </button>
            <p className="text-sm font-semibold text-amber-900 dark:text-amber-200">
              Multiple faces detected. Select your face:
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            {selectableFaces.map((f) => (
              <button
                key={f.index}
                type="button"
                onClick={() => void handleSelectFace(f.index)}
                className="cursor-pointer rounded-xl border border-amber-300 bg-white p-2 text-left transition hover:border-slate-900 dark:border-zinc-700 dark:bg-zinc-900"
              >
                {f.crop_data_url ? (
                  <img
                    src={f.crop_data_url}
                    alt={`Face ${f.index + 1}`}
                    className="h-24 w-24 rounded-lg object-cover"
                  />
                ) : null}
                <p className="mt-1.5 text-xs font-medium text-slate-900 dark:text-zinc-100">
                  Face #{f.index + 1}
                </p>
              </button>
            ))}
          </div>
        </section>
      ) : null}

      {stage === "completed" ? (
        <section className="w-full space-y-5">
          <div className="flex flex-wrap items-center justify-start gap-3">
            <button
              type="button"
              onClick={handleBack}
              className="cursor-pointer rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-800 transition hover:bg-slate-100 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800"
            >
              &larr; Back
            </button>
            <h2 className="text-lg font-semibold text-slate-900 dark:text-zinc-100">
              Your Matching Photos ({results.length})
            </h2>
          </div>
          {results.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-500 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
              {galleryInfo?.folderStatus === "indexing"
                ? `No matches yet (${galleryInfo.indexed ?? 0} of ${galleryInfo.total ?? 0} gallery photos indexed so far). Please try searching again in a minute.`
                : "No matching photos found in this gallery."}
            </div>
          ) : (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {results.map((photo, idx) => (
                <div
                  key={photo.drive_image_id}
                  className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-zinc-800 dark:bg-zinc-900"
                >
                  <div className="relative aspect-[4/3] bg-slate-100 dark:bg-zinc-950">
                    <img
                      src={getPublicImagePreviewUrl(photo.drive_file_id, "w800")}
                      alt={photo.image_name}
                      loading="lazy"
                      referrerPolicy="no-referrer"
                      onError={(e) => {
                        const fallback = getPublicImageFallbackUrl(photo.drive_file_id);
                        if (e.currentTarget.src !== fallback) {
                          e.currentTarget.src = fallback;
                        }
                      }}
                      onClick={() => setPreviewIdx(idx)}
                      className="h-full w-full cursor-pointer object-cover"
                    />
                  </div>
                  <div className="flex items-center justify-between gap-3 p-4 text-sm">
                    <span className="truncate font-medium text-slate-900 dark:text-zinc-100">
                      {photo.image_name}
                    </span>
                    <button
                      type="button"
                      disabled={downloadingId === photo.drive_image_id}
                      onClick={() =>
                        void handleDownloadPhoto(
                          photo.drive_image_id,
                          photo.drive_file_id,
                          photo.image_name
                        )
                      }
                      className="shrink-0 cursor-pointer font-medium text-slate-900 underline disabled:opacity-50 dark:text-zinc-100"
                    >
                      {downloadingId === photo.drive_image_id ? "Downloading..." : "Download"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {previewPhoto ? (
        <div
          onClick={() => setPreviewIdx(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/90 p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl bg-zinc-950 text-zinc-100"
          >
            <div className="flex items-center justify-between gap-3 border-b border-zinc-800 px-5 py-3">
              <p className="min-w-0 truncate text-sm font-semibold">{previewPhoto.image_name}</p>
              <div className="flex shrink-0 gap-2">
                <button
                  type="button"
                  disabled={downloadingId === previewPhoto.drive_image_id}
                  onClick={() =>
                    void handleDownloadPhoto(
                      previewPhoto.drive_image_id,
                      previewPhoto.drive_file_id,
                      previewPhoto.image_name
                    )
                  }
                  className="cursor-pointer rounded-lg bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-900 disabled:opacity-50"
                >
                  {downloadingId === previewPhoto.drive_image_id
                    ? "Downloading..."
                    : "Download"}
                </button>
                <button
                  type="button"
                  onClick={() => setPreviewIdx(null)}
                  className="cursor-pointer rounded-lg border border-zinc-700 px-3 py-1.5 text-xs"
                >
                  Close
                </button>
              </div>
            </div>
            <div className="flex flex-1 items-center justify-center overflow-auto p-4">
              <img
                src={getPublicImagePreviewUrl(previewPhoto.drive_file_id, "w1600")}
                alt={previewPhoto.image_name}
                referrerPolicy="no-referrer"
                onError={(e) => {
                  const fallback = getPublicImageFallbackUrl(previewPhoto.drive_file_id);
                  if (e.currentTarget.src !== fallback) {
                    e.currentTarget.src = fallback;
                  }
                }}
                className="max-h-[74vh] max-w-full rounded-lg object-contain"
              />
            </div>
            <div className="flex items-center justify-between border-t border-zinc-800 px-5 py-2.5 text-xs text-zinc-400">
              <button
                type="button"
                disabled={previewIdx === 0}
                onClick={() => setPreviewIdx((p) => (p !== null && p > 0 ? p - 1 : p))}
                className="cursor-pointer rounded border border-zinc-700 px-3 py-1 disabled:opacity-40"
              >
                Previous
              </button>
              <span>
                {(previewIdx ?? 0) + 1} / {results.length}
              </span>
              <button
                type="button"
                disabled={previewIdx === results.length - 1}
                onClick={() =>
                  setPreviewIdx((p) => (p !== null && p < results.length - 1 ? p + 1 : p))
                }
                className="cursor-pointer rounded border border-zinc-700 px-3 py-1 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
