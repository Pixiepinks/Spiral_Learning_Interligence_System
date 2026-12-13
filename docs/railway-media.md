# SLIS media on Railway

Keep the bucket private. In the web service use Railway's AWS SDK (Generic)
references for AWS_ENDPOINT_URL, AWS_S3_BUCKET_NAME, AWS_DEFAULT_REGION,
AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY. Use the supplied region (auto).
Verify a strong persistent Flask SECRET_KEY is configured for student photos
and receipts. Changing this key signs users out. Never put secrets in Git.

Deploy this version before migration. Either endpoint or bucket name activates
Railway uploads. Partial credentials cause uploads to fail. With neither set,
the old upload handlers remain available. Keep the bucket connected once
any /media/ references exist. Keep Supabase online during rollout.

## Verify the deployment

Upload a chapter thumbnail and MP3 in the existing editor. Check the bucket
files and reload the edited lesson. A /media/ URL should redirect to a signed
object URL valid for 120 seconds. Store only the stable SLIS path. Verify a
test student's profile photo is visible to its owner and an administrator
and denied to anonymous and unrelated accounts. Treat signed URLs as secrets.

## Existing media

Back up PostgreSQL and keep Supabase originals. In a shell in the deployed
web service with DATABASE_URL and SUPABASE_URL available, run in order:

1. Run `python migrate_media.py` to count matching objects and fields without writes.
2. Run `python migrate_media.py --mode copy` to copy and byte-check objects.
   This leaves database links untouched. Review counts and bucket contents.
3. During a quiet period pause edits and run `python migrate_media.py --mode apply`.
   This rechecks the source and destination and switches matching fields in
   one transaction. Concurrent field changes abort the update. Retry after
   resolving errors. Already copied objects can be reused.
4. Repeat the plan and verify zero remaining matches. Check homepage cards,
   quizzes, audio, activity JSON and private access with real accounts.

Only standard public object URLs under the configured Supabase origin in
the columns listed in migrate_media.FIELDS are included. Custom domains,
signed URLs, unreferenced objects, local static files and arbitrary HTML
are outside this migration. Unsupported matching paths stop the run.
Keep a backup of original references for targeted restoration. Rolling back
to code without /media/ support will break migrated and new links.

A zero count alone cannot establish that Supabase is unused. Audit remaining
references before retiring storage. Old public payment and profile links
remain accessible at Supabase until separately restricted there after verification.

## Read-only production diagnostics

Run this in the deployed application console before any copy or correction.

```sh
/app/.venv/bin/python migrate_media.py --mode diagnose
```

The command scans the columns in `migrate_media.FIELDS` under a PostgreSQL
read-only repeatable-read transaction. It does not import the application,
read file contents, contact storage, or update records. Keep the report
internal because it includes numeric database IDs. Each finding is one JSON
line. Wait for the final summary. If it is absent or `schema_complete` is
false, coverage is incomplete.

* `plan_conflicting_records` counts distinct table/ID pairs with at least one
  configured-origin public object URL matching the current planner's grammar
  and valid path segments, from either private bucket in a non-private field.
* `conflicting_records` also includes private sources detected in unsupported
  forms, such as signed links or escaped JSON. `conflict_references` counts
  individual occurrences. A record can have several conflicting links.
* `records_with_findings` includes all warnings. Unknown bucket names are
  suppressed. `destination` is the field's expected category for review only.
  Mixed activity JSON can include multiple types. Chapter content is generic.
  Existing migration logic usually retains the source category for public
  fields. A mismatch alone cannot establish what an object contains.

The only private destinations are student.profile_image_url and
subscription_payments.proof_url. Receipt objects and student photos remain
private even when the Supabase URL uses the public endpoint. A profile in a
lesson bucket, or a receipt in a profile field, needs separate review.
Payment QR assets are distinct from payment proofs.

Historical profile uploads (f648e05) and lesson/activity uploads (8b49964,
bcfb018) shared SUPABASE_BUCKET with different defaults. A private override
could place educational files in a private bucket. A public override could
place profile photos in a lesson bucket. The current setting cannot prove
historical use. Pasted URLs, copied activity JSON or incorrect field assignments
can produce the same symptoms. Never infer permission to publish from a path.

This is a database reference scan. It cannot verify file availability, size,
permissions, actual media type or file contents. It cannot inventory orphan
objects or references outside mapped fields. Arbitrary HTML, custom proxy
URLs and encoded or nested JSON may require manual review. A clean summary
does not authorize a migration. Keep Supabase active and review findings first.
