import type {
  ApiErrorPayload,
  AuthSession,
  BatchUploadResponse,
  EventItem,
  EventListResponse,
  EventPublicResponse,
  ConsentResponse,
  EventProcessingProgress,
  ProcessingJobList,
  SearchResultsResponse,
  PhotoListResponse,
  QRMetadata,
  StorageProvider,
  StorageProvidersResponse,
  StorageUsageResponse,
  StorageValidateResponse,
  UploadBatchListResponse,
  User,
} from "@/types/api";

export class ApiClientError extends Error {
  status: number;
  errorCode: string;
  requestId?: string | null;
  details?: Record<string, unknown>;

  constructor(message: string, status: number, payload?: ApiErrorPayload) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.errorCode = payload?.error_code || "api_error";
    this.requestId = payload?.request_id;
    this.details = payload?.details;
  }
}

let inMemoryCsrfToken = "";

export function setCsrfToken(token: string): void {
  inMemoryCsrfToken = token;
}

export function getCsrfToken(): string {
  if (typeof document !== "undefined") {
    const match = document.cookie
      .split(";")
      .map((part) => part.trim())
      .find((part) => part.startsWith("grabpic_csrf="));
    if (match) {
      return decodeURIComponent(match.slice("grabpic_csrf=".length));
    }
  }
  return inMemoryCsrfToken;
}

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = getCsrfToken();
    if (csrf) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const res = await fetch(path, {
    ...init,
    method,
    headers,
    credentials: "include",
    cache: "no-store",
  });

  if (!res.ok) {
    let payload: ApiErrorPayload | undefined;
    try {
      payload = (await res.json()) as ApiErrorPayload;
    } catch {
      payload = undefined;
    }
    throw new ApiClientError(
      payload?.message || `Request failed with status ${res.status}`,
      res.status,
      payload,
    );
  }

  return (await res.json()) as T;
}

export const api = {
  async register(input: { name: string; email: string; password: string }): Promise<AuthSession> {
    const data = await requestJson<AuthSession>("/api/auth/register", {
      method: "POST",
      body: JSON.stringify(input),
    });
    setCsrfToken(data.csrf_token);
    return data;
  },

  async login(input: { email: string; password: string }): Promise<AuthSession> {
    const data = await requestJson<AuthSession>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(input),
    });
    setCsrfToken(data.csrf_token);
    return data;
  },

  async logout(): Promise<{ message: string }> {
    const res = await requestJson<{ message: string }>("/api/auth/logout", {
      method: "POST",
    });
    setCsrfToken("");
    return res;
  },

  getMe(): Promise<User> {
    return requestJson<User>("/api/auth/me");
  },

  listEvents(limit = 50, offset = 0): Promise<EventListResponse> {
    return requestJson<EventListResponse>(`/api/events?limit=${limit}&offset=${offset}`);
  },

  getEvent(eventId: string): Promise<EventItem> {
    return requestJson<EventItem>(`/api/events/${eventId}`);
  },

  createEvent(input: {
    name: string;
    description?: string | null;
    event_date: string;
    location?: string | null;
    storage_provider: StorageProvider;
    status: "active" | "draft" | "inactive";
  }): Promise<EventItem> {
    return requestJson<EventItem>("/api/events", {
      method: "POST",
      body: JSON.stringify(input),
    });
  },

  updateEvent(
    eventId: string,
    input: Partial<{
      name: string;
      description: string | null;
      event_date: string;
      location: string | null;
      status: "active" | "draft" | "inactive";
      storage_provider: StorageProvider;
    }>,
  ): Promise<EventItem> {
    return requestJson<EventItem>(`/api/events/${eventId}`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
  },

  deleteEvent(eventId: string): Promise<{ message: string }> {
    return requestJson<{ message: string }>(`/api/events/${eventId}`, {
      method: "DELETE",
    });
  },

  getStorageProviders(): Promise<StorageProvidersResponse> {
    return requestJson<StorageProvidersResponse>("/api/storage/providers");
  },

  getStorageUsage(): Promise<StorageUsageResponse> {
    return requestJson<StorageUsageResponse>("/api/storage/usage");
  },

  validateStorageProvider(provider: StorageProvider): Promise<StorageValidateResponse> {
    return requestJson<StorageValidateResponse>("/api/storage/validate", {
      method: "POST",
      body: JSON.stringify({ provider }),
    });
  },

  getEventQr(eventId: string): Promise<QRMetadata> {
    return requestJson<QRMetadata>(`/api/events/${eventId}/qr?format=json`);
  },

  regenerateEventQr(eventId: string, rotateToken = true): Promise<QRMetadata> {
    return requestJson<QRMetadata>(`/api/events/${eventId}/qr/regenerate`, {
      method: "POST",
      body: JSON.stringify({ rotate_token: rotateToken }),
    });
  },

  listEventPhotos(eventId: string, limit = 100, offset = 0): Promise<PhotoListResponse> {
    return requestJson<PhotoListResponse>(
      `/api/events/${eventId}/photos?limit=${limit}&offset=${offset}`,
    );
  },

  deletePhoto(photoId: string): Promise<{ message: string }> {
    return requestJson<{ message: string }>(`/api/photos/${photoId}`, {
      method: "DELETE",
    });
  },

  listUploadBatches(eventId?: string, limit = 30, offset = 0): Promise<UploadBatchListResponse> {
    const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (eventId) query.set("event_id", eventId);
    return requestJson<UploadBatchListResponse>(`/api/uploads/batches?${query.toString()}`);
  },

  uploadEventPhotosWithProgress(
    eventId: string,
    files: File[],
    onProgress?: (percent: number) => void,
  ): Promise<BatchUploadResponse> {
    return new Promise((resolve, reject) => {
      const formData = new FormData();
      for (const file of files) {
        formData.append("files", file, file.name);
      }

      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/events/${eventId}/photos`, true);
      xhr.withCredentials = true;

      const csrf = getCsrfToken();
      if (csrf) {
        xhr.setRequestHeader("X-CSRF-Token", csrf);
      }

      xhr.upload.onprogress = (evt) => {
        if (evt.lengthComputable && onProgress) {
          onProgress(Math.round((evt.loaded / evt.total) * 100));
        }
      };

      xhr.onload = () => {
        try {
          const parsed = JSON.parse(xhr.responseText || "{}");
          if (xhr.status >= 200 && xhr.status < 300) {
            resolve(parsed as BatchUploadResponse);
          } else {
            reject(
              new ApiClientError(
                parsed?.message || `Upload failed with status ${xhr.status}`,
                xhr.status,
                parsed as ApiErrorPayload,
              ),
            );
          }
        } catch {
          reject(new ApiClientError(`Upload failed with status ${xhr.status}`, xhr.status));
        }
      };

      xhr.onerror = () => {
        reject(new ApiClientError("Network error while uploading files", 0));
      };

      xhr.send(formData);
    });
  },

  getPublicEvent(token: string): Promise<EventPublicResponse> {
    return requestJson<EventPublicResponse>(`/api/public/events/${encodeURIComponent(token)}`);
  },

  recordPublicConsent(eventSlug: string, eventToken: string, consentVersion: string): Promise<ConsentResponse> {
    return requestJson<ConsentResponse>(`/api/public/events/${encodeURIComponent(eventSlug)}/consent`, {
      method: "POST",
      headers: { "X-Event-Token": eventToken },
      body: JSON.stringify({ accepted: true, consent_version: consentVersion }),
    });
  },

  searchPublicEvent(
    eventSlug: string,
    eventToken: string,
    searchToken: string,
    file: File,
  ): Promise<SearchResultsResponse> {
    const form = new FormData();
    form.append("file", file, file.name);
    return requestJson<SearchResultsResponse>(
      `/api/public/events/${encodeURIComponent(eventSlug)}/search?limit=50&offset=0`,
      {
        method: "POST",
        headers: { "X-Event-Token": eventToken, "X-Search-Token": searchToken },
        body: form,
      },
    );
  },

  getEventProcessingProgress(eventId: string): Promise<EventProcessingProgress> {
    return requestJson<EventProcessingProgress>(`/api/events/${eventId}/processing-status`);
  },

  listEventProcessingJobs(eventId: string, status = "FAILED"): Promise<ProcessingJobList> {
    const query = new URLSearchParams({ status, limit: "20", offset: "0" });
    return requestJson<ProcessingJobList>(`/api/events/${eventId}/processing-jobs?${query.toString()}`);
  },

  retryPhotoProcessing(photoId: string): Promise<{ photo_id: string; job_id: string; status: string; broker_enqueued: boolean }> {
    return requestJson(`/api/photos/${photoId}/retry`, { method: "POST" });
  },

  retryFailedEventJobs(eventId: string): Promise<{ event_id: string; requeued_count: number; broker_enqueued_count: number }> {
    return requestJson(`/api/events/${eventId}/processing-jobs/retry-failed`, { method: "POST" });
  },
};
