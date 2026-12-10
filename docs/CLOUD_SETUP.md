# GRABPIC — Cloud Storage & Public Deployment Setup

## Private Cloud Object Storage (Cloudflare R2 Example)

GRABPIC works completely free of cloud dependencies using **Local Storage**. When you want private cloud storage for an event:

1. Create a **private** Cloudflare R2 bucket (disable public bucket access / `r2.dev` public URLs).
2. Create an R2 API token scoped strictly to `Object Read & Write` on that bucket.
3. Configure CORS on your R2 bucket if using direct browser presigned `PUT` uploads, permitting your frontend origin (`PUT`, `Content-Type`).
4. Set the following server-side variables in `.env` (never in `NEXT_PUBLIC_*` variables or the database):
   ```ini
   S3_ENDPOINT_URL=https://<ACCOUNT_ID>.r2.cloudflarestorage.com
   S3_ACCESS_KEY_ID=<YOUR_R2_ACCESS_KEY_ID>
   S3_SECRET_ACCESS_KEY=<YOUR_R2_SECRET_ACCESS_KEY>
   S3_BUCKET_NAME=grabpic-private-photos
   S3_REGION=auto
   S3_STORAGE_WARN_BYTES=8589934592
   S3_ESTIMATED_COST_PER_GB_USD=0.015
   ```
5. Restart the backend and validate connectivity on `/storage` or `POST /api/storage/validate`.

### Cost Safety Notice

Cloudflare R2 and other S3-compatible providers offer limited free tiers, not unlimited free storage. Storage volume and Class A/B operations beyond free allowances incur provider charges. GRABPIC tracks byte usage against `S3_STORAGE_WARN_BYTES` and displays estimated monthly storage warnings in the organizer dashboard.

## Public Deployment Checklist

1. Set `APP_ENV=production`.
2. Replace `SECRET_KEY` and `TOKEN_ENCRYPTION_KEY` with strong random values (at least 32+ characters).
3. Set `PUBLIC_BASE_URL` to your HTTPS public origin (for example `https://grabpic.university.edu`) — never leave `PUBLIC_BASE_URL` as `http://localhost:3000` in production or when printing QR codes for attendee phones.
4. Set `COOKIE_SECURE=true` (automatic when `APP_ENV=production` or `https://`).
5. Set `ENABLE_SWAGGER=false` (Swagger UI is also automatically disabled when `APP_ENV=production`).
6. If using a temporary public tunnel for demos, set `PUBLIC_BASE_URL` to the active tunnel HTTPS URL and click **Regenerate** on event QR codes if the tunnel hostname changes.
