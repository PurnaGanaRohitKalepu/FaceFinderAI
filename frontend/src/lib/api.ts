export interface ServiceStatus {
  status: string;
  detail?: string | null;
}

export interface HealthResponse {
  status: string;
  app: string;
  environment: string;
  timestamp: string;
  services: Record<string, ServiceStatus>;
}

export interface GoogleStatusResponse {
  connected: boolean;
  status: string;
  email?: string | null;
  scopes: string[];
  last_error?: string | null;
  last_synced_at?: string | null;
  my_drive_count: number;
  shared_drive_count: number;
}

export interface SyncResponse {
  status: string;
  my_drive_count: number;
  shared_drive_count: number;
  shared_drives_scanned: number;
  total_synced: number;
}

export interface DriveImageItem {
  id: number;
  drive_file_id: string;
  name: string;
  mime_type: string;
  md5_checksum?: string | null;
  sha256_checksum?: string | null;
  size_bytes?: number | null;
  modified_time?: string | null;
  drive_source: "my_drive" | "shared_drive";
  shared_drive_id?: string | null;
  shared_drive_name?: string | null;
  indexing_status: string;
  local_sha256?: string | null;
}

export interface IndexingJob {
  id: number;
  mode: string;
  status: string;
  batch_size: number;
  total_files: number;
  processed_files: number;
  skipped_files: number;
  failed_files: number;
  deleted_files: number;
  remaining_files: number;
  error_message?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface IndexingDashboardResponse {
  job: IndexingJob | null;
  counts: {
    total: number;
    indexed: number;
    pending: number;
    failed: number;
    deleted: number;
  };
}

export interface DriveImageListResponse {
  total: number;
  items: DriveImageItem[];
}

const ENV_API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "http://localhost:8000";

function resolveApiBaseUrl(): string {
  // In the browser, use same-origin Next.js /api proxy whenever accessing via LAN IP or localhost
  if (typeof window !== "undefined") {
    const isLocalDevApi =
      ENV_API_URL.startsWith("http://localhost:") ||
      ENV_API_URL.startsWith("http://127.0.0.1:");
    if (isLocalDevApi) {
      return "";
    }
  }
  return ENV_API_URL;
}

const API_BASE_URL = ENV_API_URL;

export function getApiBaseUrl(): string {
  return resolveApiBaseUrl() || (typeof window !== "undefined" ? window.location.origin : API_BASE_URL);
}

export function getGoogleConnectUrl(): string {
  return `${resolveApiBaseUrl()}/api/v1/auth/google/start`;
}

const ADMIN_TOKEN_KEY = "facefinder_admin_token";

function getStoredAdminToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage.getItem(ADMIN_TOKEN_KEY);
  } catch {
    return null;
  }
}

function setStoredAdminToken(token?: string | null): void {
  if (typeof window === "undefined") return;
  try {
    if (token) window.sessionStorage.setItem(ADMIN_TOKEN_KEY, token);
    else window.sessionStorage.removeItem(ADMIN_TOKEN_KEY);
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  if (path.startsWith("/api/v1/admin")) {
    const token = getStoredAdminToken();
    if (token && !headers.has("Authorization")) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }
  const baseUrl = resolveApiBaseUrl();
  try {
    return await fetch(`${baseUrl}${path}`, {
      ...init,
      headers,
      credentials: "include",
      cache: "no-store",
    });
  } catch {
    const target = baseUrl || (typeof window !== "undefined" ? window.location.origin : "API");
    throw new Error(
      `Cannot reach backend API (${target}). Verify the backend server is online and CORS allows this site.`
    );
  }
}

export async function fetchHealth(): Promise<{
  ok: boolean;
  statusCode: number;
  data?: HealthResponse;
  error?: string;
}> {
  try {
    const res = await fetch(`${resolveApiBaseUrl()}/health`, {
      method: "GET",
      cache: "no-store",
    });
    const data = (await res.json()) as HealthResponse;
    return {
      ok: res.ok,
      statusCode: res.status,
      data,
    };
  } catch (err) {
    return {
      ok: false,
      statusCode: 0,
      error: err instanceof Error ? err.message : "Failed to reach API",
    };
  }
}

export async function fetchGoogleStatus(): Promise<GoogleStatusResponse> {
  const res = await apiFetch("/api/v1/google/status", { method: "GET" });
  if (!res.ok) {
    throw new Error(`Status check failed (${res.status})`);
  }
  return (await res.json()) as GoogleStatusResponse;
}

export async function triggerGoogleSync(
  source: "all" | "my_drive" | "shared_drives"
): Promise<SyncResponse> {
  const res = await apiFetch("/api/v1/google/sync", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source }),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Sync failed (${res.status})`);
  }
  return (await res.json()) as SyncResponse;
}

export async function fetchDriveImages(
  source?: "my_drive" | "shared_drive"
): Promise<DriveImageListResponse> {
  const params = new URLSearchParams({ limit: "50", offset: "0" });
  if (source) {
    params.set("source", source);
  }
  const res = await apiFetch(`/api/v1/google/images?${params.toString()}`, {
    method: "GET",
  });
  if (!res.ok) {
    throw new Error(`Failed to load images (${res.status})`);
  }
  return (await res.json()) as DriveImageListResponse;
}

export async function disconnectGoogleDrive(): Promise<void> {
  const res = await apiFetch("/api/v1/google/disconnect", {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(`Disconnect failed (${res.status})`);
  }
}

export async function fetchIndexingStatus(): Promise<IndexingDashboardResponse> {
  const res = await apiFetch("/api/v1/indexing/status", { method: "GET" });
  if (!res.ok) {
    throw new Error(`Indexing status failed (${res.status})`);
  }
  return (await res.json()) as IndexingDashboardResponse;
}

export async function startIndexing(
  mode: "incremental" | "full" = "incremental",
  batchSize?: number
): Promise<IndexingJob> {
  const res = await apiFetch("/api/v1/indexing/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode, batch_size: batchSize ?? null }),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Start indexing failed (${res.status})`);
  }
  return (await res.json()) as IndexingJob;
}

export async function pauseIndexingJob(jobId: number): Promise<IndexingJob> {
  const res = await apiFetch(`/api/v1/indexing/jobs/${jobId}/pause`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(`Pause failed (${res.status})`);
  }
  return (await res.json()) as IndexingJob;
}

export async function resumeIndexingJob(jobId: number): Promise<IndexingJob> {
  const res = await apiFetch(`/api/v1/indexing/jobs/${jobId}/resume`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(`Resume failed (${res.status})`);
  }
  return (await res.json()) as IndexingJob;
}

export async function retryFailedIndexing(jobId: number): Promise<IndexingJob> {
  const res = await apiFetch(`/api/v1/indexing/jobs/${jobId}/retry-failed`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(`Retry failed (${res.status})`);
  }
  return (await res.json()) as IndexingJob;
}

export interface SelectableFaceItem {
  index: number;
  bbox: { x: number; y: number; w: number; h: number };
  confidence: number;
  blur_score: number;
  quality_passed: boolean;
  quality_reason: string;
  crop_data_url: string;
}

export interface MatchingFaceDetail {
  face_id: number;
  similarity: number;
  bbox: { x: number; y: number; w: number; h: number };
  confidence: number;
  blur_score: number;
  quality_passed: boolean;
  orientation_deg: number;
}

export interface GroupedPhotoMatch {
  drive_image_id: number;
  drive_file_id: string;
  image_name: string;
  mime_type: string;
  size_bytes?: number | null;
  modified_time?: string | null;
  drive_source: string;
  shared_drive_id?: string | null;
  shared_drive_name?: string | null;
  best_similarity: number;
  matching_faces: MatchingFaceDetail[];
}

export interface SelfieSearchResponse {
  status: "completed" | "select_face";
  faces_detected: number;
  threshold_used: number;
  selection_id?: string | null;
  selectable_faces: SelectableFaceItem[];
  grouped_results: GroupedPhotoMatch[];
}

export interface SearchHistoryItem {
  id: number;
  source_type: string;
  faces_detected: number;
  selected_face_index: number;
  similarity_threshold: number;
  matched_photos_count: number;
  matched_faces_count: number;
  status: string;
  created_at: string;
}

export async function searchBySelfie(
  file: Blob,
  filename: string,
  sourceType: "upload" | "camera",
  threshold?: number
): Promise<SelfieSearchResponse> {
  const form = new FormData();
  form.append("file", file, filename);
  form.append("source_type", sourceType);
  if (threshold !== undefined) {
    form.append("threshold", String(threshold));
  }
  const res = await apiFetch("/api/v1/selfie-search/search", {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Selfie search failed (${res.status})`);
  }
  return (await res.json()) as SelfieSearchResponse;
}

export async function selectSelfieFace(
  selectionId: string,
  faceIndex: number,
  threshold?: number
): Promise<SelfieSearchResponse> {
  const res = await apiFetch("/api/v1/selfie-search/select", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      selection_id: selectionId,
      face_index: faceIndex,
      threshold: threshold ?? null,
    }),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Face selection failed (${res.status})`);
  }
  return (await res.json()) as SelfieSearchResponse;
}

export async function fetchSearchHistory(): Promise<SearchHistoryItem[]> {
  const res = await apiFetch("/api/v1/selfie-search/history", {
    method: "GET",
  });
  if (!res.ok) {
    return [];
  }
  return (await res.json()) as SearchHistoryItem[];
}

export function getImagePreviewUrl(driveImageId: number): string {
  return `${resolveApiBaseUrl()}/api/v1/google/images/${driveImageId}/content`;
}

export function getImageDownloadUrl(driveImageId: number): string {
  return `${resolveApiBaseUrl()}/api/v1/google/images/${driveImageId}/content?download=true`;
}

export async function downloadImagesZip(driveImageIds: number[]): Promise<Blob> {
  const res = await apiFetch("/api/v1/google/images/download-zip", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ drive_image_ids: driveImageIds }),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `ZIP download failed (${res.status})`);
  }
  return await res.blob();
}

export interface PrivacySettings {
  selfie_retention_seconds: number;
  store_search_history: boolean;
  connected_email?: string | null;
}

export async function fetchPrivacySettings(): Promise<PrivacySettings> {
  const res = await apiFetch("/api/v1/privacy/settings", {
    method: "GET",
  });
  if (!res.ok) {
    throw new Error(`Failed to load privacy settings (${res.status})`);
  }
  return (await res.json()) as PrivacySettings;
}

export async function updatePrivacySettings(payload: {
  selfie_retention_seconds: number;
  store_search_history: boolean;
}): Promise<PrivacySettings> {
  const res = await apiFetch("/api/v1/privacy/settings", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Failed to save settings (${res.status})`);
  }
  return (await res.json()) as PrivacySettings;
}

export async function clearSearchHistory(): Promise<{ deleted: number }> {
  const res = await apiFetch("/api/v1/privacy/history", {
    method: "DELETE",
  });
  if (!res.ok) {
    throw new Error(`Failed to clear history (${res.status})`);
  }
  return (await res.json()) as { deleted: number };
}

export async function purgeFaceEmbeddings(): Promise<{ deleted: number }> {
  const res = await apiFetch("/api/v1/privacy/purge-embeddings", {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(`Failed to purge embeddings (${res.status})`);
  }
  return (await res.json()) as { deleted: number };
}

export interface AdminSessionStatus {
  authenticated: boolean;
  email?: string | null;
  access_token?: string | null;
}

export async function fetchAdminSession(): Promise<AdminSessionStatus> {
  const res = await apiFetch("/api/v1/admin/auth/me", { method: "GET" });
  if (!res.ok) {
    throw new Error(`Failed to check admin session (${res.status})`);
  }
  const data = (await res.json()) as AdminSessionStatus;
  if (!data.authenticated) {
    setStoredAdminToken(null);
  }
  return data;
}

export async function loginAdmin(
  email: string,
  password: string
): Promise<AdminSessionStatus> {
  const res = await apiFetch("/api/v1/admin/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Login failed (${res.status})`);
  }
  const data = (await res.json()) as AdminSessionStatus;
  setStoredAdminToken(data.access_token);
  return data;
}

export async function logoutAdmin(): Promise<void> {
  try {
    await apiFetch("/api/v1/admin/auth/logout", { method: "POST" });
  } finally {
    setStoredAdminToken(null);
  }
}

export async function updateAdminCredentials(
  currentPassword: string,
  newEmail: string,
  newPassword?: string
): Promise<AdminSessionStatus> {
  const res = await apiFetch("/api/v1/admin/auth/credentials", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      current_password: currentPassword,
      new_email: newEmail,
      new_password: newPassword || null,
    }),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Failed to update credentials (${res.status})`);
  }
  const data = (await res.json()) as AdminSessionStatus;
  if (data.access_token) {
    setStoredAdminToken(data.access_token);
  }
  return data;
}

export interface AdminDriveLinkItem {
  id: number;
  folder_id: string;
  share_url: string;
  status: string;
  total_images: number;
  indexed_images: number;
  last_error?: string | null;
}

export interface AdminDriveLinkStatus {
  connected: boolean;
  folder_id?: string | null;
  share_url?: string | null;
  status: string;
  total_images: number;
  indexed_images: number;
  last_error?: string | null;
  links?: AdminDriveLinkItem[];
}

export async function fetchAdminDriveLink(): Promise<AdminDriveLinkStatus> {
  const res = await apiFetch("/api/v1/admin/drive-link", { method: "GET" });
  if (!res.ok) {
    throw new Error(`Failed to load Drive link status (${res.status})`);
  }
  return (await res.json()) as AdminDriveLinkStatus;
}

export async function connectAdminDriveLink(shareUrl: string): Promise<AdminDriveLinkStatus> {
  const res = await apiFetch("/api/v1/admin/drive-link", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ share_url: shareUrl }),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Failed to connect Drive link (${res.status})`);
  }
  return (await res.json()) as AdminDriveLinkStatus;
}

export async function refreshAdminDriveLink(linkId?: number): Promise<AdminDriveLinkStatus> {
  const query = linkId !== undefined ? `?link_id=${linkId}` : "";
  const res = await apiFetch(`/api/v1/admin/drive-link/refresh${query}`, {
    method: "POST",
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Failed to refresh Drive folder (${res.status})`);
  }
  return (await res.json()) as AdminDriveLinkStatus;
}

export async function deleteAdminDriveLink(linkId?: number): Promise<AdminDriveLinkStatus> {
  const query = linkId !== undefined ? `?link_id=${linkId}` : "";
  const res = await apiFetch(`/api/v1/admin/drive-link${query}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Failed to delete Drive link (${res.status})`);
  }
  return (await res.json()) as AdminDriveLinkStatus;
}

export interface PublicSelfieSearchResponse {
  status: "completed" | "select_face";
  faces_detected: number;
  selfie_id?: number;
  folder_status?: string;
  indexed_images?: number;
  total_images?: number;
  selection_id?: string;
  selectable_faces?: Array<{
    index: number;
    confidence: number;
    quality_reason: string;
    crop_data_url: string;
  }>;
  results: GroupedPhotoMatch[];
}

export async function publicSelfieSearch(
  file: Blob,
  filename: string
): Promise<PublicSelfieSearchResponse> {
  const form = new FormData();
  form.append("file", file, filename);
  const res = await apiFetch("/api/v1/public/selfie-search", {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Selfie search failed (${res.status})`);
  }
  return (await res.json()) as PublicSelfieSearchResponse;
}

export async function publicSelectFace(
  selectionId: string,
  faceIndex: number
): Promise<PublicSelfieSearchResponse> {
  const res = await apiFetch("/api/v1/public/selfie-search/select", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ selection_id: selectionId, face_index: faceIndex }),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Face selection failed (${res.status})`);
  }
  return (await res.json()) as PublicSelfieSearchResponse;
}

export interface FacePositionResult {
  aligned: boolean;
  faces_detected: number;
  reason: string;
}

export async function checkPublicFacePosition(frameBlob: Blob): Promise<FacePositionResult> {
  const form = new FormData();
  form.append("file", frameBlob, "frame.jpg");
  const res = await apiFetch("/api/v1/public/face-position", {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    return { aligned: false, faces_detected: 0, reason: "error" };
  }
  return (await res.json()) as FacePositionResult;
}

export function getPublicImagePreviewUrl(driveFileId: string, size: "w800" | "w1600" = "w800"): string {
  return `https://lh3.googleusercontent.com/d/${encodeURIComponent(driveFileId)}=${size}`;
}

export function getPublicImageFallbackUrl(driveFileId: string): string {
  return `https://drive.google.com/thumbnail?id=${encodeURIComponent(driveFileId)}&sz=w1200`;
}

export function getPublicImageDownloadUrl(driveFileId: string): string {
  return `https://lh3.googleusercontent.com/d/${encodeURIComponent(driveFileId)}=s0`;
}

export interface AdminDriveImageItem {
  id: number;
  drive_file_id: string;
  name: string;
  mime_type: string;
  indexing_status: string;
  face_count: number;
}

export async function fetchAdminDriveImages(
  limit = 48,
  offset = 0
): Promise<{ total: number; items: AdminDriveImageItem[] }> {
  const res = await apiFetch(
    `/api/v1/admin/drive-images?limit=${limit}&offset=${offset}`,
    { method: "GET" }
  );
  if (!res.ok) {
    throw new Error(`Failed to load Drive images (${res.status})`);
  }
  return (await res.json()) as { total: number; items: AdminDriveImageItem[] };
}

export interface AdminSelfieItem {
  id: number;
  filename: string;
  mime_type: string;
  size_bytes: number;
  matched_count: number;
  storage_path?: string | null;
  created_at: string;
}

export async function fetchAdminSelfies(
  limit = 48,
  offset = 0
): Promise<{ total: number; items: AdminSelfieItem[] }> {
  const res = await apiFetch(
    `/api/v1/admin/selfies?limit=${limit}&offset=${offset}`,
    { method: "GET" }
  );
  if (!res.ok) {
    throw new Error(`Failed to load selfie images (${res.status})`);
  }
  return (await res.json()) as { total: number; items: AdminSelfieItem[] };
}

export function getAdminSelfieImageUrl(selfieId: number): string {
  return `${resolveApiBaseUrl()}/api/v1/admin/selfies/${selfieId}/content`;
}

export async function fetchAdminSelfieBlobUrl(selfieId: number): Promise<string> {
  const res = await apiFetch(`/api/v1/admin/selfies/${selfieId}/content`, { method: "GET" });
  if (!res.ok) {
    throw new Error(`Failed to load selfie (${res.status})`);
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

export async function deleteAdminSelfie(selfieId: number): Promise<void> {
  const res = await apiFetch(`/api/v1/admin/selfies/${selfieId}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail || `Failed to delete selfie (${res.status})`);
  }
}
