"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTheme } from "@/components/ThemeProvider";

type FullscreenDoc = Document & {
  webkitFullscreenElement?: Element | null;
  webkitExitFullscreen?: () => Promise<void> | void;
};

type FullscreenEl = HTMLElement & {
  webkitRequestFullscreen?: () => Promise<void> | void;
};

export function requestBrowserFullscreen(): void {
  if (typeof document === "undefined") return;
  const doc = document as FullscreenDoc;
  if (doc.fullscreenElement || doc.webkitFullscreenElement) return;
  const root = doc.documentElement as FullscreenEl;
  try {
    if (root.requestFullscreen) {
      void Promise.resolve(root.requestFullscreen({ navigationUI: "hide" }))
        .catch(() => root.requestFullscreen())
        .catch(() => {});
    } else if (root.webkitRequestFullscreen) {
      void Promise.resolve(root.webkitRequestFullscreen()).catch(() => {});
    }
  } catch {
    // Browser blocked automatic fullscreen without a direct user gesture
  }
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { theme, toggleTheme } = useTheme();
  const [isFullscreen, setIsFullscreen] = useState(false);
  const manualExitRef = useRef(false);

  const syncFullscreen = useCallback(() => {
    const doc = document as FullscreenDoc;
    setIsFullscreen(Boolean(doc.fullscreenElement || doc.webkitFullscreenElement));
  }, []);

  useEffect(() => {
    syncFullscreen();
    // Attempt auto-fullscreen immediately on page load (works in kiosk/permissive browsers)
    requestBrowserFullscreen();

    // Standard browsers require a trusted user activation event (click/touchend/keydown)
    const onUserGesture = (event: Event) => {
      if (manualExitRef.current) return;
      if (
        event.target instanceof Element &&
        event.target.closest("[data-fullscreen-toggle]")
      ) {
        return;
      }
      requestBrowserFullscreen();
    };

    const onFsChange = () => {
      syncFullscreen();
    };

    window.addEventListener("click", onUserGesture, { capture: true, passive: true });
    window.addEventListener("touchend", onUserGesture, { capture: true, passive: true });
    window.addEventListener("keydown", onUserGesture, { capture: true, passive: true });
    document.addEventListener("fullscreenchange", onFsChange);
    document.addEventListener("webkitfullscreenchange", onFsChange);
    return () => {
      window.removeEventListener("click", onUserGesture, { capture: true });
      window.removeEventListener("touchend", onUserGesture, { capture: true });
      window.removeEventListener("keydown", onUserGesture, { capture: true });
      document.removeEventListener("fullscreenchange", onFsChange);
      document.removeEventListener("webkitfullscreenchange", onFsChange);
    };
  }, [syncFullscreen]);

  const toggleFullscreen = async () => {
    const doc = document as FullscreenDoc;
    if (doc.fullscreenElement || doc.webkitFullscreenElement) {
      manualExitRef.current = true;
      try {
        if (doc.exitFullscreen) await doc.exitFullscreen();
        else if (doc.webkitExitFullscreen) await doc.webkitExitFullscreen();
      } catch {
        // Ignore exit errors
      }
    } else {
      manualExitRef.current = false;
      requestBrowserFullscreen();
    }
  };

  return (
    <div className="flex min-h-[100dvh] w-full flex-col bg-slate-50 text-slate-900 transition-colors dark:bg-zinc-950 dark:text-zinc-100">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/90 backdrop-blur dark:border-zinc-800 dark:bg-zinc-950/90">
        <div className="flex h-16 w-full items-center justify-between px-4 sm:px-8">
          <Link
            href="/"
            className="flex items-center gap-2 text-base font-semibold tracking-tight text-slate-900 dark:text-zinc-50"
          >
            <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-slate-900 text-xs font-bold text-white dark:bg-zinc-100 dark:text-zinc-900">
              FF
            </span>
            <span>FaceFinder AI</span>
          </Link>

          <div className="flex items-center gap-2">
            <button
              type="button"
              data-fullscreen-toggle="true"
              onClick={() => void toggleFullscreen()}
              aria-label="Toggle full screen"
              className="cursor-pointer rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              {isFullscreen ? "Exit Full" : "Full Screen"}
            </button>
            <button
              type="button"
              onClick={toggleTheme}
              aria-label="Toggle theme"
              className="cursor-pointer rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              {theme === "light" ? "Dark" : "Light"}
            </button>
          </div>
        </div>
      </header>

      <main className="w-full flex-1 px-4 py-4 sm:px-8">{children}</main>

      <footer className="border-t border-slate-200/70 py-3 text-center text-xs text-slate-500 dark:border-zinc-800/70 dark:text-zinc-400">
        Made by Gana Rohith
      </footer>
    </div>
  );
}
