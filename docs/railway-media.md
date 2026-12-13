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
