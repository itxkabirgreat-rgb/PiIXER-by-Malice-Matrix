import { z } from "zod";

export const passwordPolicySchema = z
  .string()
  .min(8, "Password must be at least 8 characters")
  .max(128, "Password must not exceed 128 characters")
  .regex(/[a-z]/, "Password must include at least one lowercase letter")
  .regex(/[A-Z]/, "Password must include at least one uppercase letter")
  .regex(/\d/, "Password must include at least one digit")
  .regex(/[^A-Za-z0-9]/, "Password must include at least one special character");

export const registerSchema = z.object({
  name: z.string().trim().min(2, "Full name must be at least 2 characters").max(120),
  email: z.string().trim().email("Enter a valid email address"),
  password: passwordPolicySchema,
});

export const loginSchema = z.object({
  email: z.string().trim().email("Enter a valid email address"),
  password: z.string().min(1, "Password is required").max(128),
});

export const createEventSchema = z.object({
  name: z.string().trim().min(2, "Event name must be at least 2 characters").max(200),
  description: z.string().trim().max(5000).optional().or(z.literal("")),
  event_date: z.string().min(1, "Event date and time are required"),
  location: z.string().trim().max(255).optional().or(z.literal("")),
  storage_provider: z.enum(["local", "s3"]),
  status: z.enum(["active", "draft", "inactive"]),
});

export const updateEventSchema = z.object({
  name: z.string().trim().min(2, "Event name must be at least 2 characters").max(200),
  description: z.string().trim().max(5000).optional().or(z.literal("")),
  event_date: z.string().min(1, "Event date is required"),
  location: z.string().trim().max(255).optional().or(z.literal("")),
  status: z.enum(["active", "draft", "inactive"]),
  storage_provider: z.enum(["local", "s3"]).optional(),
});

export type RegisterFormValues = z.infer<typeof registerSchema>;
export type LoginFormValues = z.infer<typeof loginSchema>;
export type CreateEventFormValues = z.infer<typeof createEventSchema>;
export type UpdateEventFormValues = z.infer<typeof updateEventSchema>;
