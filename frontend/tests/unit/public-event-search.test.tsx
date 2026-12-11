import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import PublicEventPage from "@/app/e/[token]/page";
import { api } from "@/lib/api";

vi.mock("next/navigation", () => ({ useParams: () => ({ token: "qr-secret-token-value" }) }));
vi.mock("@/lib/api", () => ({
  api: {
    getPublicEvent: vi.fn(),
    recordPublicConsent: vi.fn(),
    searchPublicEvent: vi.fn(),
  },
  ApiClientError: class ApiClientError extends Error {},
}));

const notice = {
  consent_version: "test-consent-v1",
  purpose: "Search photographs in this event.",
  face_processing_explanation: "Local face detection and alignment are used.",
  embedding_explanation: "A temporary vector is compared to this event only.",
  retention_policy: "Selfie and temporary vector are deleted after search.",
  score_disclaimer: "Similarity is not a probability.",
};

describe("PublicEventPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getPublicEvent).mockResolvedValue({
      name: "Test Event",
      description: null,
      event_date: "2026-12-25T10:00:00Z",
      location: null,
      status: "active",
      photo_count: 4,
      public_slug: "test-event",
      phase2_ready: true,
      consent_notice: notice,
    });
    vi.mocked(api.recordPublicConsent).mockResolvedValue({
      search_id: "session-1",
      search_token: "short-lived-session-secret",
      event_slug: "test-event",
      consent_accepted: true,
      consent_version: notice.consent_version,
      consented_at: "2026-12-12T00:00:00Z",
      status: "consented",
      expires_at: "2026-12-12T00:15:00Z",
      consent_notice: notice,
    });
    vi.mocked(api.searchPublicEvent).mockResolvedValue({
      search_id: "session-1",
      search_token: null,
      event_slug: "test-event",
      status: "completed",
      index_status: "complete",
      index_notice: null,
      score_type: "cosine_similarity",
      score_disclaimer: notice.score_disclaimer,
      threshold_used: 0.45,
      total_matches: 0,
      limit: 50,
      offset: 0,
      has_more: false,
      results: [],
    });
  });

  it("records consent and shows the backend no-match state", async () => {
    const user = userEvent.setup();
    render(<PublicEventPage />);

    expect(await screen.findByRole("heading", { name: "Test Event" })).toBeTruthy();
    await user.click(screen.getByRole("checkbox"));
    const file = new File(["jpeg"], "selfie.jpg", { type: "image/jpeg" });
    fireEvent.change(screen.getByLabelText("Choose one clear selfie"), {
      target: { files: [file] },
    });
    await user.click(screen.getByRole("button", { name: "Find my photos" }));

    await waitFor(() => expect(api.searchPublicEvent).toHaveBeenCalled());
    expect(api.recordPublicConsent).toHaveBeenCalledWith(
      "test-event",
      "qr-secret-token-value",
      notice.consent_version,
    );
    expect(api.searchPublicEvent).toHaveBeenCalledWith(
      "test-event",
      "qr-secret-token-value",
      "short-lived-session-secret",
      file,
    );
    expect(await screen.findByText("No matching photos found")).toBeTruthy();
  });
});
