# Phase 3 · Reviewed legacy lesson images

This workflow only considers the configured Supabase public object prefix
for student-profile-images in lesson_slide.image_url and lesson_slide.activity_json.
The ordinary migration still rejects private sources in public fields.
Keep Supabase running. No command deletes files or changes bucket permissions.

## Prerequisites

Use the deployed web service console in /app. Keep the Railway bucket private.
Check its five AWS SDK references and SUPABASE_URL. Keep a recent PostgreSQL
backup. Configure the following in Railway Variables before opening review.

* MEDIA_REVIEW_KEY must be a separate, cryptographically random secret of at
  least 32 characters. Generate it with a password manager and back it up
  securely. Losing or rotating it makes existing manifests unreadable.
* Use a strong persistent Flask SECRET_KEY of at least 32 characters and a
  private ADMIN_PASSWORD of at least 12 characters. Changing SECRET_KEY
  invalidates existing sessions. Log in at /admin-login over HTTPS.

Only authorized service operators should have console, storage or secret
access. Share no screenshots of image contents, keys or signed download URLs.
The review feature is unavailable without the review key. Disable access
afterward by removing it from the running service while keeping the backup.

## 1. Read-only inventory

```sh
cd /app
/app/.venv/bin/python reviewed_media.py inventory
```

Check the diagnostic summary against the baseline of 27 records and 147
references. The final inventory counts distinct source paths. Discrepancies
need investigation. The 9 other findings should be checked against the audit
lines for external, inline, local or other references. These are never followed
or rewritten. The inventory downloads eligible source bytes into memory only,
checks format, size, dimensions and metadata, and prints opaque IDs and counts.
It never creates a review, copies files or updates the database.

The historical profiles used student_ID_timestamp and students/ID paths.
Proofs used student-ID/plan paths. Historical lesson images used lesson-ID
and slide-ID folders with generated names, or grade/module/chapter select-color
paths. The latter have no lesson ID. New and temporary slide paths may lack
a permanent slide ID. These patterns only determine review eligibility.
Unknown paths, noncanonical JSON contexts, conflicting usage, unreadable files
and failed sanitization stay unresolved. Reference checks compare
paths across mapped fields and additional sensitive and URL columns, including
escaped aliases. They cannot identify unrelated copies under different names
or determine whether a pictured person is a student.

### Phase 3.1 validation report

Run inventory first. The last JSON line contains the following counts.

* `failure_counts` groups blockers by code, once per distinct source per reason.
  A source can have several reference blockers. A blocked source is never
  downloaded for inspection. HTTP statuses 401, 403, 404, 429, redirects and
  server errors have separate codes. Network timeouts, connection failures,
  transfer failures, empty files and the 10 MiB input limit are distinguished.
  Unsupported formats, decode errors, excessive dimensions (over 16 million
  pixels), animation, bad color profiles and failed sanitization stay blocked.
* `adjustment_counts` counts extension mismatches and EXIF, XMP, comment
  and other metadata detected on eligible objects. An image may contribute
  to several counts. These are recoverable findings, not approvals.
* `audit_counts` groups external, local, inline and other out-of-scope
  references. Compare with the previous seven local and two external links.
  The audit does not fetch or rewrite those links.

The historical select-color uploader (bcfb018) used .png even for JPEG or
WebP bytes. The other historical lesson handlers preserved uploaded bytes
including metadata. Neither establishes how many production files are affected.

The review pipeline applies orientation before removing metadata. Rotations
of 90 or 270 degrees swap stored width and height. It preserves displayed
dimensions and alpha, converts embedded color profiles to sRGB, and exports
fresh PNG, lossless WebP or high-quality JPEG pixels. JPEG re-encoding may
introduce small differences. The verified format determines the extension.
Metadata stripping cannot remove information visible in the image.

Create fresh review batches after upgrading from Phase 3. Original and
sanitized SHA-256 values, format and pipeline version are bound to each
decision and retained in encrypted rollback records. The server regenerates
and checks the exact bytes on preview, approval, plan, copy and apply. A file
or encoder change that changes either digest requires fresh review. Keep the
same deployed build through the batch. Earlier rollback records remain usable.

## 2. Create a review and inspect each image

```sh
/app/.venv/bin/python reviewed_media.py review
```

This repeats discovery and writes an encrypted inventory to the private
Railway bucket. It does not copy images or update database rows. Open the
printed /admin/lesson-media/... path on the same HTTPS host as the administrator
login. The final 32 characters are the batch ID. Review each image, checksum
and usage. Approve only known educational images safe for public delivery,
based on the exact sanitized preview. Reject or skip any personal, financial,
ambiguous or incorrectly assigned image. No bulk approval is available.

The form expires after 15 minutes. Reload it to continue. Decisions are
write-once per review. A review expires after seven days. Start a fresh review
after edits, expiration or an incorrect decision. Do not run an old batch.
Skipping leaves an object unapproved. A plan includes every approved object
in that batch, excluding skipped, rejected and ineligible objects.

## 3. Plan and copy

Replace the placeholders with the printed IDs. Keep them for verification
and recovery. Set the shell variables again if you reconnect.

```sh
BATCH='REPLACE_WITH_BATCH_ID'
/app/.venv/bin/python reviewed_media.py plan --batch "$BATCH"
```

Check approved and unresolved counts. If no objects were approved, the command
stops. The plan is a SHA-256 fingerprint of the selected manifest. An altered
approval set requires a new plan. After reviewing the counts run the following.

```sh
PLAN='REPLACE_WITH_64_CHARACTER_PLAN'
/app/.venv/bin/python reviewed_media.py copy --batch "$BATCH" --plan "$PLAN"
```

Copy writes approved sanitized bytes only, using random immutable lesson keys.
It requires conditional writes and verifies each destination by reading it
back. Retries reuse matching copies. A mismatch stops the process. Only the
database apply step changes lesson links. Treat copied lesson keys as public
through SLIS from the moment they are written.

## 4. Apply and verify

Pause application edits and storage changes during copy and apply. Use a
quiet window. Apply rechecks source and destination and saves an encrypted
rollback manifest before briefly locking the inspected PostgreSQL tables
against writes with NOWAIT. Any changed field or new private usage aborts
the transaction. A busy table may require a retry. Storage and PostgreSQL
cannot share an atomic transaction. Failed operations may leave unlinked
objects or a prepared rollback manifest. Check verification before retrying.

```sh
/app/.venv/bin/python reviewed_media.py apply --batch "$BATCH" --plan "$PLAN"
/app/.venv/bin/python reviewed_media.py verify --plan "$PLAN"
/app/.venv/bin/python reviewed_media.py inventory
```

Verify checks every copied checksum and the exact post-update fields. Review
remaining counts, test mixed activities, and check that anonymous requests for
profile images and receipts remain denied. Partial approvals leave unresolved
references. Start a new inventory for them. Do not run the general apply
command as part of this procedure.

## Recovery only

```sh
/app/.venv/bin/python reviewed_media.py rollback --plan "$PLAN"
```

This restores exact original fields in one transaction only if they still
match the applied values. It cannot undo unrelated edits or revoke links to
copied objects. If a private image was approved in error, restrict delivery
immediately and escalate for secure removal of that specific copy. Supabase
originals remain intact. Manifest files under _slis_review/v1 are encrypted
and authenticated and never served by /media/. Retain the key and manifests
for as long as rollback is needed.
