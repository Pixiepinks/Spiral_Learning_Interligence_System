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
and unsupported image metadata stay unresolved. Reference checks compare
paths across mapped fields and additional sensitive and URL columns, including
escaped aliases. They cannot identify unrelated copies under different names
or determine whether a pictured person is a student.

## 2. Create a review and inspect each image

```sh
/app/.venv/bin/python reviewed_media.py review
```

This repeats discovery and writes an encrypted inventory to the private
Railway bucket. It does not copy images or update database rows. Open the
printed /admin/lesson-media/... path on the same HTTPS host as the administrator
login. The final 32 characters are the batch ID. Review each image, checksum
and usage. Approve only known educational images safe for public delivery,
including any original metadata. Reject or skip any personal, financial,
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

Copy writes approved originals only, using random immutable lesson keys.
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
