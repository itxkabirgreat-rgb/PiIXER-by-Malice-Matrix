export type StorageProvider = "local" | "s3";
export type EventStatus = "draft" | "active" | "inactive" | "deleting" | "delete_failed";

export interface User {
  id: string;
  name: string;
  email: string;
  role: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AuthSession {
  user: User;
  csrf_token: string;
  expires_at: string;
}

export interface EventItem {
  id: string;
  organizer_id: string;
  name: string;
  description: string | null;
  event_date: string;
  location: string | null;
  public_slug: string;
  public_url: string | null;
  status: EventStatus;
  storage_provider: StorageProvider;
  storage_locked: boolean;
  photo_count: number;
  storage_bytes: number;
  queued_jobs_count: number;
  created_at: string;
  updated_at: string;
}

export interface EventListResponse {
  items: EventItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface EventPublicResponse {
  name: string;
  description: string | null;
  event_date: string;
  location: string | null;
  status: string;
  photo_count: number;
  phase2_ready: boolean;
}

export interface QRMetadata {
  event_id: string;
  public_url: string;
  public_slug: string;
  status: string;
  base_url: string;
  is_localhost_url: boolean;
  token_created_at: string;
  png_download_path: string;
  svg_download_path: string;
}

export interface StorageProviderInfo {
  provider: StorageProvider;
  display_name: string;
  description: string;
  configured: boolean;
  available: boolean;
  healthy: boolean;
  missing_config: string[];
  error_message: string | null;
  destination_summary: string;
  details: Record<string, unknown>;
}

export interface StorageProvidersResponse {
  providers: StorageProviderInfo[];
  default_provider: StorageProvider;
}

export interface StorageProviderUsage {
  provider: StorageProvider;
  configured: boolean;
  available: boolean;
  object_count: number;
  total_bytes: number;
  database_photo_count: number;
  database_photo_bytes: number;
  warn_threshold_bytes: number | null;
  threshold_exceeded: boolean;
  estimated_monthly_cost_usd: number | null;
  cost_warning: string | null;
  error_message: string | null;
}

export interface StorageUsageResponse {
  organizer_total_photos: number;
  organizer_total_bytes: number;
  providers: StorageProviderUsage[];
}

export interface StorageValidateResponse {
  provider: StorageProvider;
  valid: boolean;
  configured: boolean;
  healthy: boolean;
  missing_config: string[];
  message: string;
  details: Record<string, unknown>;
}

export interface PhotoItem {
  id: string;
  event_id: string;
  upload_batch_id: string | null;
  storage_provider: StorageProvider;
  storage_key: string;
  thumbnail_storage_key: string | null;
  original_filename: string;
  file_hash: string;
  mime_type: string;
  file_size: number;
  width: number;
  height: number;
  upload_status: string;
  processing_status: string;
  capture_timestamp: string | null;
  created_at: string;
  download_url: string;
  thumbnail_url: string | null;
}

export interface PhotoListResponse {
  items: PhotoItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface BatchUploadItem {
  id: string | null;
  original_filename: string;
  status: "uploaded" | "duplicate" | "failed";
  file_hash: string | null;
  file_size: number;
  photo_id: string | null;
  error_code: string | null;
  error_message: string | null;
  photo: PhotoItem | null;
}

export interface BatchUploadResponse {
  batch_id: string;
  event_id: string;
  storage_provider: StorageProvider;
  status: string;
  total_files: number;
  completed_files: number;
  duplicate_files: number;
  failed_files: number;
  total_bytes: number;
  items: BatchUploadItem[];
}

export interface UploadBatchSummary {
  id: string;
  event_id: string;
  event_name: string | null;
  storage_provider: StorageProvider;
  status: string;
  total_files: number;
  completed_files: number;
  duplicate_files: number;
  failed_files: number;
  total_bytes: number;
  created_at: string;
  updated_at: string;
  items: BatchUploadItem[];
}

export interface UploadBatchListResponse {
  items: UploadBatchSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApiErrorPayload {
  error_code?: string;
  message?: string;
  request_id?: string | null;
  details?: Record<string, unknown>;
}
