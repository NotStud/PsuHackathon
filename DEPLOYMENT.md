# Server deployment

The root Dockerfile builds the React app and runs FastAPI as one service. The
server serves the UI and `/api` on the same origin; no separate Vite server is
needed. All shared game data stays in the existing Supabase PostgreSQL database.

## Container hosting

1. Choose a hosting provider that runs Docker web services, or use a Docker server.
2. Build from the repository root using `Dockerfile`.
3. Set `DATABASE_URL` as a secret environment variable in the host dashboard.
   Use the Supabase Session pooler URI shown in `Backend/.env.example`. Do not
   put the database password in Git or frontend environment variables.
4. Expose the service using the host's `PORT` variable (defaults to 8000).
5. Enable HTTPS on its public address. Camera and phone motion require HTTPS.
6. Open the public address, register, create a league, and share its join code.

Startup creates missing tables and enables RLS. The database connection must have
permission to create the tables and access them with RLS enabled, as in local use.
An existing league keeps its saved cooldown when deploying new frontend options.

## Docker server commands

Run these from the repository root:

```bash
docker build -t snipe .
docker run -d --name snipe --restart unless-stopped \
  --env-file Backend/.env -p 127.0.0.1:8000:8000 snipe
```

Place an HTTPS reverse proxy in front of port 8000. Share that proxy's domain.
This binds the application to loopback so the proxy handles public access.

## Verify after deployment

Open `/docs` and the home page. On two separate browsers, register players and
join the same league. Submit a snipe, verify the shared leaderboard and cooldown,
and reload to confirm persistence. Check camera and motion permission on a phone.

Players sign up with a display name, email, and password (4–128 characters).
Signing in with the same credentials restores the same leagues and scores on
another device. Passwords are stored as salted PBKDF2-SHA256 hashes, using
600,000 iterations, and session tokens are stored as hashes. Sessions expire
after 30 days; logout revokes the current session. Five failed password attempts
lock that account for 15 minutes. Email verification and password-reset emails
are not implemented yet.

Existing players should open the same site in the browser they used before this
update and create an account when prompted. The old browser token proves
ownership and attaches the account to that player, preserving leagues and scores.
Without that token, an old display-name player cannot be claimed by name alone.
The original site hostname must be used because browser storage is per origin.

The new `accounts` and `account_sessions` tables are created at startup alongside
the existing tables. No existing player or score tables are replaced. Do not
remove the legacy `player_sessions` table until existing players have upgraded.

Password storage reference: https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html

## Render setup

A `render.yaml` Blueprint is included for a free Docker web service.

1. Commit and push the app and deployment files to your GitHub repository.
2. Create a Render account and connect that repository.
3. Choose New > Blueprint and select the repository containing `render.yaml`.
4. Enter `DATABASE_URL` in Render when prompted, using your existing Supabase URI.
5. Deploy and open the HTTPS `onrender.com` address shown in the service dashboard.
6. Share that URL and the league join code with friends.

Alternatively choose New > Web Service, select Docker and the repository root,
choose Free, and add the same `DATABASE_URL` secret. The Dockerfile handles the
build and start commands. Render's free web service sleeps after 15 minutes
without traffic; the next request wakes it. No extra database is needed.

## Custom domain: sniped.photo

Use the existing Render service and the same DATABASE_URL. Adding a hostname does
not require copying or replacing the database. API requests use relative `/api`
paths, so the frontend automatically calls the backend through the new domain.

1. Deploy the email/password account changes first. Existing players should
   create their account on the old Render address, in their original browser,
   before moving to the new domain. Browser tokens do not cross domains.
2. Open the existing Render service > Settings > Custom Domains, add
   `sniped.photo`, and save. Render also adds the matching `www` hostname.
3. At the DNS provider, configure the root and `www` records shown by Render.
   Use its provider-specific instructions, especially for Cloudflare.
   Change only the web-host records; keep email and verification records.
4. Return to Render and verify the domains. Wait for HTTPS certificate issuance.
5. Test https://sniped.photo/ on desktop and phone. Sign in with an existing
   account and confirm its leagues and scores are present.
6. Share the new address. Keep the old Render hostname available while players
   finish attaching accounts to their old browser sessions.

Official instructions: https://render.com/docs/custom-domains


The merged league rules use the same plural-named Supabase tables as accounts.
Startup adds the shooter cooldown, bonus settings, round timestamp, and request
ID columns to existing tables using additive `ADD COLUMN IF NOT EXISTS`
statements. Existing leagues default to no extra shooter cooldown or bonuses;
new league requests can configure them. Challenges use `snipe_challenges`.

## Private Cloudflare R2 storage on Render

Keep the existing Render Docker service and Supabase DATABASE_URL. No separate API host is needed.
The app creates the media_tickets and snipe_thumbnails tables at startup. PostgreSQL needs the same table creation and
RLS permissions as the other tables. Use a separate test bucket for staging.

1. [Create a private Standard R2 bucket](https://developers.cloudflare.com/r2/buckets/create-buckets/).
   Leave public access disabled. Do not apply a general expiration rule to the bucket.
2. Under the bucket settings, paste the contents of [r2-cors.json](r2-cors.json) into
   [CORS policy](https://developers.cloudflare.com/r2/buckets/cors/). Add the exact Render preview
   origin or http://127.0.0.1:5173 only to a test bucket if needed.
3. Create [R2 S3 credentials](https://developers.cloudflare.com/r2/api/tokens/) with Object Read & Write
   scoped to that bucket. Use the default jurisdiction and the Access Key ID and Secret Access Key.
4. Deploy this code to Render, then set these four variables together in the service's Environment
   settings and redeploy. Never put credentials in Git, frontend variables, chat or screenshots.
   Keep DATABASE_URL in place. Refresh old browser tabs after enabling R2.

       R2_ACCOUNT_ID=<32-character Cloudflare account ID>
       R2_BUCKET=<bucket name>
       R2_ACCESS_KEY_ID=<S3 access key ID>
       R2_SECRET_ACCESS_KEY=<S3 secret access key>

5. Use a test league and the browser Network tab. A photo should produce a small POST to /uploads,
   two binary PUTs directly to R2 (up to 600 KiB for the photo and 60 KiB for its preview),
   then a small POST to /snipes containing one uploadId. New posts fetch the preview on scroll
   and fetch the full photo when opened. Older posts use their existing photo for both views.
   Check that a league member can view the photo via a redirect, and an outsider cannot.
   Keep signed URLs private. They grant temporary access to one object.
   Check the Render logs, R2 usage and Supabase egress after a test session.

With all four variables absent, development uses bounded inline images in the configured database.
Partial configuration fails startup. Once you have R2 references, keep R2 configured to read them.
The application never falls back to database uploads on an R2 error. JPEG proof uploads have a
3-minute write URL, 15-minute claim window and up to eight pending shots per player.
The server checks size, MIME and JPEG prefix, not full image validity. Profile photos go through
the server (64 KiB maximum decoded) and are stored in the same bucket. Downloads use 5-minute
signed URLs. Every five minutes while running the server removes up to 50 expired tickets and their
objects, including abandoned previews and proofs, replaced avatars and deleted league photos. There is no automatic
expiration of active proofs. Keep an eye on usage and set provider alerts.

### Optional migration of existing inline photos

Back up the database first. Deploy the R2-enabled app and verify a new photo before applying.
From the repo root in a trusted environment with the target DATABASE_URL and matching R2 settings,
run the following using the project Python interpreter. Verify the target database before applying.
The first command only reports counts and candidate IDs.

    python Backend/migrate_media.py
    python Backend/migrate_media.py --apply --limit 25

Repeat small batches until the dry run reports zero. Each batch handles up to the limit per table.
Old HTTPS references are untouched. Each inline image is copied and read back to check MIME type and
SHA-256 before committing its reference, one row at a time. This uses database egress once for the copy.
Interrupted copies or failed verification may leave unreferenced objects under backfill/. Check database
references before manually removing them. Never delete the bucket to roll back. Restoring an earlier
database backup also rolls back game changes made since that backup.
