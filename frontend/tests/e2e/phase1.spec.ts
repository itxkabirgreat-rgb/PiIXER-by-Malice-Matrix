import { test, expect } from "@playwright/test";
import zlib from "node:zlib";

function makeTinyPngBuffer(r: number, g: number, b: number): Buffer {
  // Minimal valid 8x8 RGB PNG generator (zero external dependencies)
  const width = 8;
  const height = 8;
  const raw = Buffer.alloc((width * 3 + 1) * height);
  for (let y = 0; y < height; y++) {
    const rowStart = y * (width * 3 + 1);
    raw[rowStart] = 0; // filter none
    for (let x = 0; x < width; x++) {
      const px = rowStart + 1 + x * 3;
      raw[px] = r;
      raw[px + 1] = g;
      raw[px + 2] = b;
    }
  }
  const crcTable = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) {
      c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    crcTable[n] = c >>> 0;
  }
  const crc32 = (buf: Buffer) => {
    let c = 0xffffffff;
    for (let i = 0; i < buf.length; i++) {
      c = crcTable[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
    }
    return (c ^ 0xffffffff) >>> 0;
  };
  const chunk = (type: string, data: Buffer) => {
    const len = Buffer.alloc(4);
    len.writeUInt32BE(data.length, 0);
    const typeBuf = Buffer.from(type, "ascii");
    const crcBuf = Buffer.alloc(4);
    crcBuf.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
    return Buffer.concat([len, typeBuf, data, crcBuf]);
  };
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 2; // RGB
  const idat = zlib.deflateSync(raw);
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk("IHDR", ihdr),
    chunk("IDAT", idat),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

test.describe("GRABPIC Phase 1 End-to-End Browser Flows", () => {
  test("unauthorized navigation redirects protected pages to /login", async ({ page }) => {
    for (const protectedPath of ["/dashboard", "/events", "/storage", "/uploads"]) {
      await page.goto(protectedPath);
      await expect(page).toHaveURL(/\/login/);
    }
  });

  test("organizer registration, login, storage selection, event creation, QR, bulk upload, and refresh", async ({
    page,
  }) => {
    const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
    const email = `e2e-${uniqueSuffix}@university.edu`;
    const password = "EventPass123!";
    const eventName = `Convocation E2E ${uniqueSuffix}`;

    // 1. Register with validation check first
    await page.goto("/register");
    await page.fill("#reg-name", "E2E Organizer");
    await page.fill("#reg-email", email);
    await page.fill("#reg-password", "weak");
    await page.click('button[type="submit"]');
    await expect(page.getByText(/Password must be at least 8 characters/i)).toBeVisible();

    await page.fill("#reg-password", "lowercaseonly");
    await page.click('button[type="submit"]');
    await expect(page.getByText(/Password must include/i)).toBeVisible();

    await page.fill("#reg-password", password);
    await page.click('button[type="submit"]');
    await expect(page).toHaveURL(/\/dashboard/);
    await expect(page.getByText("E2E Organizer")).toBeVisible();

    // 2. Sign out and test Login browser flow
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login/);

    await page.fill("#login-email", email);
    await page.fill("#login-password", password);
    await page.click('button[type="submit"]');
    await expect(page).toHaveURL(/\/dashboard/);

    // 3. Create Event & verify Dual Storage selection UI
    await page.goto("/events/new");
    await expect(page.getByRole("radio", { name: /LOCAL STORAGE/i })).toBeVisible();
    await expect(page.getByRole("radio", { name: /CLOUD STORAGE/i })).toBeVisible();

    await page.fill("#ev-name", eventName);
    await page.fill("#ev-location", "Main Convocation Hall");
    await page.getByRole("button", { name: /Create Event & Generate QR/i }).click();
    await expect(page).toHaveURL(/\/events\/[0-9a-f-]+$/);
    const eventUrl = page.url();
    const eventId = eventUrl.split("/").pop()!;

    // 4. QR display, PNG/SVG download, and rotation
    await page.goto(`/events/${eventId}/qr`);
    const qrInput = page.getByLabel("Attendee public URL");
    await expect(qrInput).toHaveValue(/\/e\/.+/);
    const initialPublicUrl = await qrInput.inputValue();

    const qrImg = page.locator(`img[alt*="QR code"]`);
    await expect(qrImg).toBeVisible();
    const naturalWidth = await qrImg.evaluate((el: HTMLImageElement) => el.naturalWidth);
    expect(naturalWidth).toBeGreaterThan(0);

    const [pngDownload] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("link", { name: /Download PNG/i }).click(),
    ]);
    expect(pngDownload.suggestedFilename()).toMatch(/\.png$/);

    const [svgDownload] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("link", { name: /Download SVG/i }).click(),
    ]);
    expect(svgDownload.suggestedFilename()).toMatch(/\.svg$/);

    // Rotate QR token and verify old link fails while new link resolves
    await page.getByRole("button", { name: /Rotate QR Token/i }).click();
    await page.getByRole("button", { name: /Confirm Rotate/i }).click();
    await expect(qrInput).not.toHaveValue(initialPublicUrl);
    const rotatedPublicUrl = await qrInput.inputValue();

    // Check rotated URL in browser
    const oldTokenPath = new URL(initialPublicUrl).pathname;
    const newTokenPath = new URL(rotatedPublicUrl).pathname;
    await page.goto(oldTokenPath);
    await expect(page.getByText(/Event Link Unavailable/i)).toBeVisible();
    await page.goto(newTokenPath);
    await expect(page.getByText("Verified Event Link")).toBeVisible();
    await expect(page.getByText(eventName)).toBeVisible();

    // 5. Bulk Upload flow + Duplicate check
    await page.goto(`/events/${eventId}/upload`);
    const fileInput = page.getByLabel("Select event photos");
    const png1 = makeTinyPngBuffer(255, 60, 60);
    const png2 = makeTinyPngBuffer(60, 140, 255);

    await fileInput.setInputFiles([
      { name: "stage-1.png", mimeType: "image/png", buffer: png1 },
      { name: "crowd-2.png", mimeType: "image/png", buffer: png2 },
    ]);
    await page.getByRole("button", { name: /Upload Batch/i }).click();
    await expect(page.getByText("2 Uploaded", { exact: true })).toBeVisible();

    // Re-upload png1 to confirm duplicate detection UI
    await fileInput.setInputFiles([{ name: "stage-1.png", mimeType: "image/png", buffer: png1 }]);
    await page.getByRole("button", { name: /Upload Batch/i }).click();
    await expect(page.getByText("1 Duplicate", { exact: true })).toBeVisible();

    // 6. Storage page and Upload History page render live backend data
    await page.goto("/storage");
    await expect(page.getByText("Local Server Usage")).toBeVisible();
    await page.goto("/uploads");
    await expect(page.getByText(eventName).first()).toBeVisible();

    // 7. Dashboard refresh shows real persisted statistics
    await page.goto("/dashboard");
    await expect(page.getByText(eventName)).toBeVisible();
    await page.reload();
    await expect(page.getByText(eventName)).toBeVisible();
    await expect(page.getByText(/2 photos/i).first()).toBeVisible();
  });

  test("mobile viewport (375x812) renders responsive layout without overflow", async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto("/");
    await expect(page.getByRole("link", { name: "GRABPIC" })).toBeVisible();
    const scrollW = await page.evaluate(() => document.documentElement.scrollWidth);
    expect(scrollW).toBeLessThanOrEqual(377);

    await page.goto("/login");
    await expect(page.getByRole("heading", { name: /Organizer sign in/i })).toBeVisible();
  });
});
