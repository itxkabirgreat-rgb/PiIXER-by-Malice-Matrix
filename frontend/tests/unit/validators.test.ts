import { describe, it, expect } from "vitest";
import { createEventSchema, loginSchema, registerSchema } from "@/lib/validators";

describe("Frontend Zod Form Schemas", () => {
  it("validates organizer registration and rejects weak passwords", () => {
    expect(
      registerSchema.safeParse({
        name: "Campus Lead",
        email: "lead@university.edu",
        password: "StrongPassword123!",
      }).success,
    ).toBe(true);

    const weak = registerSchema.safeParse({
      name: "Campus Lead",
      email: "lead@university.edu",
      password: "weak",
    });
    expect(weak.success).toBe(false);
  });

  it("rejects malformed email in login schema", () => {
    expect(loginSchema.safeParse({ email: "bad-email", password: "x" }).success).toBe(false);
    expect(
      loginSchema.safeParse({ email: "org@uni.edu", password: "MyPassword123!" }).success,
    ).toBe(true);
  });

  it("validates event creation storage provider options", () => {
    expect(
      createEventSchema.safeParse({
        name: "Spring Convocation",
        event_date: "2026-12-25T10:00",
        storage_provider: "local",
        status: "active",
      }).success,
    ).toBe(true);

    expect(
      createEventSchema.safeParse({
        name: "Spring Convocation",
        event_date: "2026-12-25T10:00",
        storage_provider: "dropbox",
        status: "active",
      }).success,
    ).toBe(false);
  });
});
