"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { SkeletonCard, SkeletonGrid } from "@/components/Skeleton";
import {
  connectAdminDriveLink,
  deleteAdminDriveLink,
  deleteAdminSelfie,
  fetchAdminDriveImages,
  fetchAdminDriveLink,
  fetchAdminSelfieBlobUrl,
  fetchAdminSelfies,
  fetchAdminSession,
  getPublicImageDownloadUrl,
  getPublicImageFallbackUrl,
  getPublicImagePreviewUrl,
  loginAdmin,
  logoutAdmin,
  refreshAdminDriveLink,
  updateAdminCredentials,
  type AdminDriveImageItem,
  type AdminDriveLinkStatus,
  type AdminSelfieItem,
} from "@/lib/api";

function PasswordInput({
  id,
  value,
  onChange,
  required,
  minLength,
  autoComplete,
  placeholder,
  inputClassName,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  required?: boolean;
  minLength?: number;
  autoComplete?: string;
  placeholder?: string;
  inputClassName: string;
}) {
  const [visible, setVisible] = useState(false);

  return (
    <div className="relative mt-1.5">
      <input
        id={id}
        type={visible ? "text" : "password"}
        required={required}
        minLength={minLength}
        autoComplete={autoComplete}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={`${inputClassName} pr-10`}
      />
      <button
        type="button"
        onClick={() => setVisible((v) => !v)}
        aria-label={visible ? "Hide password" : "Show password"}
        className="absolute inset-y-0 right-0 flex cursor-pointer items-center px-3 text-slate-400 transition hover:text-slate-700 dark:text-zinc-400 dark:hover:text-zinc-200"
      >
        {visible ? (
          <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
            <path d="M17.94 17.94A10.94 10.94 0 0 1 12 20c-7 0-11-8-11-8a21.8 21.8 0 0 1 5.06-6.94M9.9 4.24A10.94 10.94 0 0 1 12 4c7 0 11 8 11 8a21.8 21.8 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24" />
            <line x1="1" y1="1" x2="23" y2="23" />
          </svg>
        ) : (
          <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
            <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
            <circle cx="12" cy="12" r="3" />
          </svg>
        )}
      </button>
    </div>
  );
}

function AdminSelfieThumb({ selfieId, alt }: { selfieId: number; alt: string }) {
  const [src, setSrc] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    let objUrl: string | null = null;
    void fetchAdminSelfieBlobUrl(selfieId)
      .then((url) => {
        if (active) {
          objUrl = url;
          setSrc(url);
        } else {
          URL.revokeObjectURL(url);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [selfieId]);

  if (!src) {
    return <div className="h-full w-full animate-pulse bg-slate-200 dark:bg-zinc-800" />;
  }
  return <img src={src} alt={alt} className="h-full w-full object-cover" />;
}

export default function AdminPage() {
  const [authChecked, setAuthChecked] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [adminEmail, setAdminEmail] = useState("");
  const [loginEmail, setLoginEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [loggingIn, setLoggingIn] = useState(false);

  const [currentPassword, setCurrentPassword] = useState("");
  const [newEmail, setNewEmail] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [savingCreds, setSavingCreds] = useState(false);

  const [shareUrl, setShareUrl] = useState("");
  const [status, setStatus] = useState<AdminDriveLinkStatus | null>(null);
  const [images, setImages] = useState<AdminDriveImageItem[]>([]);
  const [totalImages, setTotalImages] = useState(0);
  const [selfies, setSelfies] = useState<AdminSelfieItem[]>([]);
  const [totalSelfies, setTotalSelfies] = useState(0);
  const [deletingSelfieId, setDeletingSelfieId] = useState<number | null>(null);
  const [downloadingId, setDownloadingId] = useState<number | null>(null);
  const [limit, setLimit] = useState(48);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [activeLinkId, setActiveLinkId] = useState<number | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const loadImages = useCallback(async (pageLimit: number) => {
    try {
      const data = await fetchAdminDriveImages(pageLimit, 0);
      setImages(data.items);
      setTotalImages(data.total);
    } catch {
      // Ignore if DB is offline; status card shows DB error
    }
  }, []);

  const loadSelfies = useCallback(async () => {
    try {
      const data = await fetchAdminSelfies(48, 0);
      setSelfies(data.items);
      setTotalSelfies(data.total);
    } catch {
      // Ignore if DB is offline
    }
  }, []);

  const loadAdminData = useCallback(async () => {
    setLoading(true);
    await Promise.all([
      fetchAdminDriveLink()
        .then((res) => {
          setStatus(res);
        })
        .catch((e) => {
          setErr(
            e instanceof Error
              ? `Cannot reach backend API: ${e.message}`
              : "Cannot reach backend API."
          );
        }),
      loadImages(48),
      loadSelfies(),
    ]).finally(() => setLoading(false));
  }, [loadImages, loadSelfies]);

  useEffect(() => {
    fetchAdminSession()
      .then((res) => {
        if (res.authenticated && res.email) {
          setAuthenticated(true);
          setAdminEmail(res.email);
          setNewEmail(res.email);
          void loadAdminData();
        } else {
          setLoading(false);
        }
      })
      .catch((e) => {
        setErr(
          e instanceof Error
            ? `Cannot reach backend API: ${e.message}`
            : "Cannot reach backend API."
        );
        setLoading(false);
      })
      .finally(() => setAuthChecked(true));
  }, [loadAdminData]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoggingIn(true);
    setErr(null);
    setMsg(null);
    try {
      const res = await loginAdmin(loginEmail.trim(), loginPassword);
      setAuthenticated(true);
      setAdminEmail(res.email || loginEmail.trim());
      setNewEmail(res.email || loginEmail.trim());
      setLoginPassword("");
      await loadAdminData();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Invalid email or password.");
    } finally {
      setLoggingIn(false);
    }
  };

  const handleLogout = async () => {
    await logoutAdmin().catch(() => {});
    setAuthenticated(false);
    setAdminEmail("");
    setStatus(null);
    setImages([]);
    setSelfies([]);
    setMsg(null);
    setErr(null);
  };

  const handleUpdateCredentials = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingCreds(true);
    setErr(null);
    setMsg(null);
    try {
      const res = await updateAdminCredentials(
        currentPassword,
        newEmail.trim(),
        newPassword.trim() || undefined
      );
      setAdminEmail(res.email || newEmail.trim());
      setNewEmail(res.email || newEmail.trim());
      setCurrentPassword("");
      setNewPassword("");
      setMsg("Admin email & password updated in database.");
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Failed to update admin credentials.");
    } finally {
      setSavingCreds(false);
    }
  };

  useEffect(() => {
    if (status?.status !== "indexing") return;
    const t = setInterval(() => {
      void fetchAdminDriveLink()
        .then((next) => {
          setStatus(next);
          if (next.status === "ready") {
            setMsg(`Drive folder ready: ${next.indexed_images} of ${next.total_images} image(s) indexed.`);
          }
        })
        .catch(() => {});
      void loadImages(limit);
    }, 3000);
    return () => clearInterval(t);
  }, [status?.status, limit, loadImages]);

  const handleRefreshDrive = async (linkId?: number) => {
    setRefreshing(true);
    setActiveLinkId(linkId ?? null);
    setErr(null);
    setMsg(null);
    try {
      const res = await refreshAdminDriveLink(linkId);
      setStatus(res);
      await Promise.all([loadImages(limit), loadSelfies()]);
      setMsg(
        res.status === "indexing"
          ? `Found new Drive images (${res.indexed_images} of ${res.total_images} indexed so far). Continuing in background...`
          : `Refreshed Drive folder(s): ${res.indexed_images} of ${res.total_images} image(s) indexed.`
      );
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Failed to refresh Drive images.");
    } finally {
      setRefreshing(false);
      setActiveLinkId(null);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!shareUrl.trim()) return;
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const res = await connectAdminDriveLink(shareUrl.trim());
      setStatus(res);
      setShareUrl("");
      await loadImages(limit);
      setMsg(
        res.status === "indexing"
          ? `Added Drive folder (${res.folder_id}). Indexing in background (${res.indexed_images} / ${res.total_images} total across ${res.links?.length ?? 1} link(s))...`
          : `Added Drive folder (${res.folder_id})! Total indexed: ${res.indexed_images} of ${res.total_images} image(s) across ${res.links?.length ?? 1} link(s).`
      );
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Failed to connect Drive share link.");
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (linkId?: number) => {
    setBusy(true);
    setActiveLinkId(linkId ?? null);
    setErr(null);
    setMsg(null);
    try {
      const res = await deleteAdminDriveLink(linkId);
      setStatus(res);
      if (linkId === undefined || (res.links?.length ?? 0) === 0) {
        setShareUrl("");
      }
      await loadImages(limit);
      setMsg(
        linkId !== undefined
          ? "Drive link deleted from database."
          : "All Drive links deleted from database. You can now paste and connect a new link."
      );
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Failed to delete Drive link.");
    } finally {
      setBusy(false);
      setActiveLinkId(null);
    }
  };

  const handleDeleteSelfie = async (selfieId: number) => {
    setDeletingSelfieId(selfieId);
    setErr(null);
    setMsg(null);
    try {
      await deleteAdminSelfie(selfieId);
      setSelfies((prev) => prev.filter((s) => s.id !== selfieId));
      setTotalSelfies((prev) => Math.max(0, prev - 1));
      setMsg(`Deleted selfie #${selfieId} from database and storage.`);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Failed to delete selfie.");
    } finally {
      setDeletingSelfieId(null);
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
      if (!res.ok) throw new Error(`Download failed (${res.status})`);
      const blob = await res.blob();
      const blobUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = blobUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Failed to download image.");
    } finally {
      setDownloadingId(null);
    }
  };

  if (!authChecked) {
    return (
      <div className="mx-auto max-w-md py-12">
        <SkeletonCard />
      </div>
    );
  }

  if (!authenticated) {
    return (
      <div className="mx-auto max-w-md space-y-6 py-12">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-zinc-50">
              Admin Login
            </h1>
            <p className="mt-1 text-sm text-slate-600 dark:text-zinc-400">
              Sign in with your admin email and password.
            </p>
          </div>
          <Link
            href="/"
            className="shrink-0 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            User Page
          </Link>
        </div>

        {err ? (
          <div className="break-words rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900 dark:border-rose-900/50 dark:bg-rose-950/40 dark:text-rose-200">
            {err}
          </div>
        ) : null}

        <form
          onSubmit={(e) => void handleLogin(e)}
          className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm dark:border-zinc-800 dark:bg-zinc-900"
        >
          <div>
            <label
              htmlFor="admin-login-email"
              className="block text-sm font-medium text-slate-900 dark:text-zinc-100"
            >
              Email
            </label>
            <input
              id="admin-login-email"
              type="email"
              required
              autoComplete="username"
              placeholder="example@facefinder.com"
              value={loginEmail}
              onChange={(e) => setLoginEmail(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:focus:border-zinc-400"
            />
          </div>

          <div>
            <label
              htmlFor="admin-login-password"
              className="block text-sm font-medium text-slate-900 dark:text-zinc-100"
            >
              Password
            </label>
            <PasswordInput
              id="admin-login-password"
              required
              autoComplete="current-password"
              placeholder="Enter password"
              value={loginPassword}
              onChange={setLoginPassword}
              inputClassName="w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:focus:border-zinc-400"
            />
          </div>

          <button
            type="submit"
            disabled={loggingIn || !loginEmail.trim() || !loginPassword}
            className="w-full cursor-pointer rounded-lg bg-slate-900 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200"
          >
            {loggingIn ? "Signing in..." : "Sign In"}
          </button>
        </form>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6 py-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-zinc-50">
            Admin — Connect Google Drive Link
          </h1>
          <p className="mt-1 text-sm text-slate-600 dark:text-zinc-400">
            Signed in as <strong className="text-slate-900 dark:text-zinc-100">{adminEmail}</strong>.
            Paste your Google Drive folder share link below.
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Link
            href="/"
            className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            Open User Page
          </Link>
          <button
            type="button"
            onClick={() => void handleLogout()}
            className="cursor-pointer rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            Sign Out
          </button>
        </div>
      </div>

      {msg ? (
        <div className="break-words rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900 dark:border-emerald-900/50 dark:bg-emerald-950/40 dark:text-emerald-200">
          {msg}
        </div>
      ) : null}

      {err ? (
        <div className="break-words rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900 dark:border-rose-900/50 dark:bg-rose-950/40 dark:text-rose-200">
          {err}
        </div>
      ) : null}

      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm dark:border-zinc-800 dark:bg-zinc-900"
      >
        <div>
          <label
            htmlFor="drive-share-link"
            className="block text-sm font-medium text-slate-900 dark:text-zinc-100"
          >
            Add Google Drive Folder Share Link
          </label>
          <input
            id="drive-share-link"
            type="text"
            required
            placeholder="https://drive.google.com/drive/folders/..."
            value={shareUrl}
            onChange={(e) => setShareUrl(e.target.value)}
            className="mt-2 w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:focus:border-zinc-400"
          />
          <p className="mt-1.5 text-xs text-slate-500 dark:text-zinc-400">
            Make sure each folder is shared as &ldquo;Anyone with the link → Viewer&rdquo;. You can add multiple Drive folder links and guests will be matched across all of them.
          </p>
        </div>

        <div className="flex flex-wrap gap-3">
          <button
            type="submit"
            disabled={busy || !shareUrl.trim()}
            className="w-full cursor-pointer rounded-lg bg-slate-900 px-5 py-2.5 text-sm font-medium text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60 sm:w-auto dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200"
          >
            {busy && activeLinkId === null ? "Adding..." : "Add & Index Drive Link"}
          </button>
          {(status?.links?.length ?? 0) > 0 || status?.folder_id ? (
            <>
              <button
                type="button"
                disabled={busy || refreshing}
                onClick={() => void handleRefreshDrive()}
                className="w-full cursor-pointer rounded-lg border border-slate-300 bg-white px-5 py-2.5 text-sm font-medium text-slate-800 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60 sm:w-auto dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:hover:bg-zinc-800"
              >
                {refreshing && activeLinkId === null ? "Refreshing All..." : "Refresh All Links"}
              </button>
              <button
                type="button"
                disabled={busy || refreshing}
                onClick={() => void handleDelete()}
                className="w-full cursor-pointer rounded-lg border border-rose-200 bg-rose-50 px-5 py-2.5 text-sm font-medium text-rose-800 transition hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-60 sm:w-auto dark:border-rose-900/50 dark:bg-rose-950/40 dark:text-rose-200 dark:hover:bg-rose-950/60"
              >
                Delete All Links
              </button>
            </>
          ) : null}
        </div>
      </form>

      {loading ? (
        <SkeletonCard />
      ) : status ? (
        <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 text-sm shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <span className="font-medium text-slate-900 dark:text-zinc-100">
                Connected Drive Links ({status.links?.length ?? (status.folder_id ? 1 : 0)})
              </span>
              {(status.links?.length ?? 0) > 0 || status.folder_id ? (
                <p className="mt-0.5 text-xs text-slate-500 dark:text-zinc-400">
                  Total Indexed:{" "}
                  <strong className="text-slate-900 dark:text-zinc-100">
                    {status.indexed_images}
                  </strong>{" "}
                  / {status.total_images}
                </p>
              ) : null}
            </div>
            <span
              className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold uppercase ${
                status.connected
                  ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900/50 dark:bg-emerald-950/40 dark:text-emerald-200"
                  : status.status === "error"
                    ? "border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-900/50 dark:bg-rose-950/40 dark:text-rose-200"
                    : "border-slate-200 bg-slate-100 text-slate-700 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
              }`}
            >
              {status.status.replace("_", " ")}
            </span>
          </div>

          {status.links && status.links.length > 0 ? (
            <div className="space-y-3">
              {status.links.map((link, idx) => (
                <div
                  key={link.id}
                  className="flex flex-col gap-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3.5 sm:flex-row sm:items-center sm:justify-between dark:border-zinc-800 dark:bg-zinc-950/60"
                >
                  <div className="min-w-0 space-y-1 text-xs text-slate-600 dark:text-zinc-400">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-slate-900 dark:text-zinc-100">
                        Link #{idx + 1}
                      </span>
                      <span
                        className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${
                          link.status === "ready"
                            ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900/50 dark:bg-emerald-950/40 dark:text-emerald-200"
                            : link.status === "error"
                              ? "border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-900/50 dark:bg-rose-950/40 dark:text-rose-200"
                              : "border-slate-200 bg-slate-100 text-slate-700 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
                        }`}
                      >
                        {link.status.replace("_", " ")}
                      </span>
                      <span>
                        <strong className="text-slate-900 dark:text-zinc-100">
                          {link.indexed_images}
                        </strong>{" "}
                        / {link.total_images} images
                      </span>
                    </div>
                    <p className="break-all font-mono text-[11px]">Folder ID: {link.folder_id}</p>
                    <p className="truncate text-[11px] text-slate-500 dark:text-zinc-500">
                      {link.share_url}
                    </p>
                    {link.last_error ? (
                      <p className="break-words text-[11px] text-rose-600 dark:text-rose-400">
                        {link.last_error}
                      </p>
                    ) : null}
                  </div>
                  <div className="flex shrink-0 flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busy || refreshing}
                      onClick={() => void handleRefreshDrive(link.id)}
                      className="cursor-pointer rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800"
                    >
                      {refreshing && activeLinkId === link.id ? "Refreshing..." : "Refresh"}
                    </button>
                    <button
                      type="button"
                      disabled={busy || refreshing}
                      onClick={() => void handleDelete(link.id)}
                      className="cursor-pointer rounded-md border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-800 transition hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-rose-900/50 dark:bg-rose-950/40 dark:text-rose-200 dark:hover:bg-rose-950/60"
                    >
                      {busy && activeLinkId === link.id ? "Deleting..." : "Delete"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          ) : status.folder_id ? (
            <div className="space-y-1 pt-1 text-xs text-slate-600 dark:text-zinc-400">
              <p className="break-all font-mono">Folder ID: {status.folder_id}</p>
              <p>
                Indexed Images:{" "}
                <strong className="text-slate-900 dark:text-zinc-100">
                  {status.indexed_images}
                </strong>{" "}
                / {status.total_images}
              </p>
            </div>
          ) : (
            <p className="text-xs text-slate-500 dark:text-zinc-400">
              No Google Drive folder connected yet.
            </p>
          )}

          {status.last_error && (!status.links || status.links.length === 0) ? (
            <p className="break-words rounded-md bg-rose-50 p-2.5 text-xs text-rose-700 dark:bg-rose-950/40 dark:text-rose-300">
              {status.last_error}
            </p>
          ) : null}
        </div>
      ) : null}

      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold text-slate-900 dark:text-zinc-100">
            User Selfie Images ({totalSelfies})
          </h2>
          <button
            type="button"
            onClick={() => void loadSelfies()}
            className="cursor-pointer rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            Refresh Selfies
          </button>
        </div>

        {loading ? (
          <SkeletonGrid count={4} />
        ) : selfies.length === 0 ? (
          <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
            No user selfie images stored yet.
          </div>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {selfies.map((s) => (
              <div
                key={s.id}
                className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-zinc-800 dark:bg-zinc-900"
              >
                <div className="relative aspect-[4/3] bg-slate-100 dark:bg-zinc-950">
                  <AdminSelfieThumb selfieId={s.id} alt={s.filename} />
                  <span className="absolute top-2 right-2 rounded-full bg-black/75 px-2 py-0.5 text-[11px] font-medium text-white">
                    {s.matched_count} match(es)
                  </span>
                </div>
                <div className="space-y-2 p-3 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-medium text-slate-900 dark:text-zinc-100">
                      {s.filename}
                    </span>
                    <span className="shrink-0 text-slate-400">
                      {new Date(s.created_at).toLocaleDateString()}
                    </span>
                  </div>
                  <button
                    type="button"
                    disabled={deletingSelfieId === s.id}
                    onClick={() => void handleDeleteSelfie(s.id)}
                    className="w-full cursor-pointer rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-800 transition hover:bg-rose-100 disabled:opacity-50 dark:border-rose-900/50 dark:bg-rose-950/40 dark:text-rose-200 dark:hover:bg-rose-950/60"
                  >
                    {deletingSelfieId === s.id ? "Deleting..." : "Delete"}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold text-slate-900 dark:text-zinc-100">
            Images from Shared Drive ({totalImages})
          </h2>
          <button
            type="button"
            disabled={refreshing || !(status?.folder_id || status?.share_url)}
            onClick={() => void handleRefreshDrive()}
            className="cursor-pointer rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {refreshing ? "Refreshing..." : "Refresh Images"}
          </button>
        </div>

        {loading ? (
          <SkeletonGrid count={6} />
        ) : images.length === 0 ? (
          <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
            No images indexed from this Drive link yet.
          </div>
        ) : (
          <>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {images.map((img) => (
                <div
                  key={img.id}
                  className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-zinc-800 dark:bg-zinc-900"
                >
                  <div className="relative aspect-[4/3] bg-slate-100 dark:bg-zinc-950">
                    <img
                      src={getPublicImagePreviewUrl(img.drive_file_id, "w800")}
                      alt={img.name}
                      loading="lazy"
                      referrerPolicy="no-referrer"
                      onError={(e) => {
                        const fallback = getPublicImageFallbackUrl(img.drive_file_id);
                        if (e.currentTarget.src !== fallback) {
                          e.currentTarget.src = fallback;
                        }
                      }}
                      className="h-full w-full object-cover"
                    />
                    <span className="absolute top-2 right-2 rounded-full bg-black/75 px-2 py-0.5 text-[11px] font-medium text-white">
                      {img.face_count} face(s)
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2 p-3 text-xs">
                    <span className="truncate font-medium text-slate-900 dark:text-zinc-100">
                      {img.name}
                    </span>
                    <button
                      type="button"
                      disabled={downloadingId === img.id}
                      onClick={() => void handleDownloadPhoto(img.id, img.drive_file_id, img.name)}
                      className="shrink-0 cursor-pointer font-medium text-slate-700 underline disabled:opacity-50 dark:text-zinc-300"
                    >
                      {downloadingId === img.id ? "..." : "Download"}
                    </button>
                  </div>
                </div>
              ))}
            </div>

            {images.length < totalImages ? (
              <div className="flex justify-center pt-2">
                <button
                  type="button"
                  onClick={() => {
                    const next = limit + 48;
                    setLimit(next);
                    void loadImages(next);
                  }}
                  className="cursor-pointer rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
                >
                  Load More ({images.length} / {totalImages})
                </button>
              </div>
            ) : null}
          </>
        )}
      </section>

      <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-zinc-100">
            Admin Account Settings
          </h2>
          <p className="mt-1 text-xs text-slate-500 dark:text-zinc-400">
            Update the admin email and password stored in the database.
          </p>
        </div>

        <form onSubmit={(e) => void handleUpdateCredentials(e)} className="grid gap-4 sm:grid-cols-3">
          <div>
            <label
              htmlFor="admin-new-email"
              className="block text-xs font-medium text-slate-700 dark:text-zinc-300"
            >
              Email
            </label>
            <input
              id="admin-new-email"
              type="email"
              required
              placeholder="example@facefinder.com"
              value={newEmail}
              onChange={(e) => setNewEmail(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            />
          </div>

          <div>
            <label
              htmlFor="admin-current-password"
              className="block text-xs font-medium text-slate-700 dark:text-zinc-300"
            >
              Current Password
            </label>
            <PasswordInput
              id="admin-current-password"
              required
              autoComplete="current-password"
              placeholder="Enter current password"
              value={currentPassword}
              onChange={setCurrentPassword}
              inputClassName="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            />
          </div>

          <div>
            <label
              htmlFor="admin-new-password"
              className="block text-xs font-medium text-slate-700 dark:text-zinc-300"
            >
              New Password (optional, min 6 chars)
            </label>
            <PasswordInput
              id="admin-new-password"
              minLength={6}
              autoComplete="new-password"
              placeholder="Leave blank to keep current"
              value={newPassword}
              onChange={setNewPassword}
              inputClassName="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            />
          </div>

          <div className="sm:col-span-3">
            <button
              type="submit"
              disabled={savingCreds || !currentPassword || !newEmail.trim()}
              className="cursor-pointer rounded-lg bg-slate-900 px-5 py-2 text-sm font-medium text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200"
            >
              {savingCreds ? "Saving..." : "Save Email & Password"}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
