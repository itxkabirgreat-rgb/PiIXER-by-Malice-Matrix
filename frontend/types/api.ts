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
  public_slug: string;
  phase2_ready: boolean;
  consent_notice: ConsentNotice;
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


export interface ConsentNotice {
  consent_version: string;
  purpose: string;
  face_processing_explanation: string;
  embedding_explanation: string;
  retention_policy: string;
  score_disclaimer: string;
}

export interface ConsentResponse {
  search_id: string;
  search_token: string;
  event_slug: string;
  consent_accepted: boolean;
  consent_version: string;
  consented_at: string;
  status: string;
  expires_at: string;
  consent_notice: ConsentNotice;
}

export interface SearchMatch {
  photo_id: string;
  match_score: number;
  score_type: "cosine_similarity";
  matched_face_count: number;
  thumbnail_url: string;
  download_url: string;
  url_expires_at: string;
}

export interface SearchResultsResponse {
  search_id: string;
  search_token: string | null;
  event_slug: string;
  status: string;
  index_status: "complete" | "indexing_in_progress" | "partial" | "empty";
  index_notice: string | null;
  score_type: "cosine_similarity";
  score_disclaimer: string;
  threshold_used: number | null;
  total_matches: number;
  limit: number;
  offset: number;
  has_more: boolean;
  results: SearchMatch[];
}

export interface EventProcessingProgress {
  event_id: string;
  total_photos: number;
  pending: number;
  queued: number;
  processing: number;
  retrying: number;
  completed: number;
  completed_no_faces: number;
  partially_completed: number;
  failed: number;
  total_detected_faces: number;
  total_rejected_faces: number;
  worker_vision_health: {
    healthy: boolean;
    degraded: boolean;
    reason: string | null;
    device_mode: string;
    detector_model_key: string | null;
    recognizer_model_key: string | null;
    embedding_dimension: number | null;
  };
}

export interface ProcessingJob {
  id: string;
  photo_id: string;
  event_id: string;
  job_type: string;
  idempotency_key: string;
  status: string;
  attempts: number;
  max_attempts: number;
  retryable: boolean | null;
  error_code: string | null;
  last_error: string | null;
  faces_detected_count: number;
  faces_rejected_count: number;
  queued_at: string;
  started_at: string | null;
  heartbeat_at: string | null;
  next_retry_at: string | null;
  completed_at: string | null;
  updated_at: string;
}

export interface ProcessingJobList {
  items: ProcessingJob[];
  total: number;
  limit: number;
  offset: number;
}
