# SLIS final media audit

## Read-only Railway commands

Use the application service console after the verifier is deployed. Keep the
original MEDIA_REVIEW_KEY and Railway bucket references in place. The script
does not import app.py, start migrations, generate signed URLs or perform
storage writes. PostgreSQL uses a read-only repeatable-read snapshot. Storage
is checked separately, so use a quiet period and repeat on concurrent edits.

```sh
cd /app
/app/.venv/bin/python -B final_media.py --plan 9219f5676f1c4228eaa3e23dda488ab7b80a44d5a5d4aed8fd791d84f797fbfe
```

The default command makes no Supabase requests. A general-pattern-only result
needs additional evidence. While Supabase is available, this second read-only
command also checks the original public URLs preserved in the encrypted
reviewed fields where a later general replacement was detected.

```sh
/app/.venv/bin/python -B final_media.py --plan 9219f5676f1c4228eaa3e23dda488ab7b80a44d5a5d4aed8fd791d84f797fbfe --compare-overlap
```

This opt-in check requires the original SUPABASE_URL and bucket mapping.
It only follows the configured HTTPS project origin under supabase.co and
known public buckets. It sends no service-role key, follows no redirects,
and does not fetch arbitrary URLs found in current database rows. Keep the
last JSON line. Exit 1 means incomplete evidence or findings to investigate.
Exit 0 means the mapped integrity checks passed. Neither authorizes shutdown.

## Interpreting the evidence

* Authentication uses the Fernet key and verifies the bucket and plan-specific
  object path. The verifier reconstructs recorded before/after substitutions,
  source field hashes, expected occurrences and destination bindings. The
  rollback record has no batch ID, so it cannot independently recompute the
  original batch-plus-items plan fingerprint. No approval is issued.
* A prior strict ValueError can come from a different whole field, a checksum
  failure, configuration or manifest context. Missing S3 objects normally
  raise ClientError and invalid encryption keys can raise InvalidToken. Check
  the manifest status, reviewed_objects, reviewed_references, reviewed_fields
  and other_changes independently. No output includes source URLs or filenames.
* Each approved URL must appear in the original lesson, slide, column and
  exact JSON key/list position. Missing rows, duplicates, moves, swaps,
  malformed JSON, unauthorized edits and changes in unrelated values require
  investigation. Serialization-only changes preserve JSON values. A reviewed
  field can legitimately contain other URLs. A general-source-match means a
  current public original hashes to the replacement key and the destination
  is checked separately. This does not establish the identity of the editor.
* The general migration retained no historical per-object or per-field
  manifest. The console totals count source/target pairs. SHA-256 content
  keys can deduplicate identical bytes. Check all currently referenced
  content keys across migrate_media.FIELDS against their bytes. Even if
  56 keys in 55 fields match, historical completeness, orphaned objects and
  substitutions outside the reviewed snapshot cannot be independently proven.
  Compare a pre-general database backup or inventory if available.
* Existing strict verify and rollback retain whole-field equality. A later
  migration can invalidate that equality. Never use rollback to diagnose this.

## Reference audit

The report lists lesson 3 thumbnail_url, question 20 and 30–34 image_url,
question 34 drag_container_image_url, and chapter_learning_content 1
content_url. The supplied counts do not establish the individual assignments.
For local paths the command resolves static/ and build/web/assets/ and
decodes the file, avoiding false positives from the SPA HTML fallback.
The local-tracked-image state requires matching path and SHA-256 in
docs/media-baseline.json from Git revision 122e1fc. A changed or
untracked local image requires review before the next redeployment.
The repository contains nine tracked question PNGs. The legacy disk upload
handler also wrote into static/images/questions, so a local path alone
does not guarantee persistence.

External-unverified means no direct Supabase indicator was found. The
command does not fetch arbitrary external links. Check the thumbnail, quiz
and chapter views in a browser, including redirects and network responses.
Verify external ownership, longevity and absence of indirect Supabase
requests. Signed URLs, proxies, external video providers, unmapped text
columns and custom domains cannot be cleared solely by this scan.

## Dependency inventory at main 122e1fc

| Classification | Evidence and operational impact |
|---|---|
| Active runtime | Gunicorn imports app.py, which runs PostgreSQL startup routines using DATABASE_URL. Authentication uses Flask sessions, application credentials and database models. No Supabase SDK, auth or explicit database client was found. Confirm the actual database host and Railway service reference separately. |
| Active runtime | media_storage.py uses boto3 for private S3 storage and short-lived signed downloads. The five AWS settings, SECRET_KEY, owner/admin checks and appropriate bucket access are essential. Existing absolute Supabase links still require their source service wherever rendered. |
| Conditional runtime fallback | All 14 upload handlers select Railway with AWS_ENDPOINT_URL or AWS_S3_BUCKET_NAME. Partial configuration fails. Without both selectors, 13 legacy handlers use SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY. SUPABASE_BUCKET can override lesson/activity and profile destinations. One question handler falls back to ephemeral local disk. Keep the fallback disabled by a complete Railway configuration. |
| Migration only | migrate_media.py, lesson_inventory.py, media_diagnostics.py, reviewed_media.py and the administrator lesson_review.py workflow use the old origin or references for discovery, preview, revalidation and copying. The optional overlap check uses public originals. Existing strict verification also calls the inventory, which requires SUPABASE_URL. lesson_images.py processes bytes locally. |
| Recovery | Encrypted rollback data requires MEDIA_REVIEW_KEY, the original Railway bucket and PostgreSQL. Restoring old references would require Supabase objects to remain available. Preserve every manifest, original and key. The general migration has no equivalent undo manifest. |
| Obsolete examples and non-operational mentions | Two sample JSON documents in docs contain placeholder Supabase URLs. Do not import them verbatim. The privacy notice mentions Supabase. Test fixtures contain example URLs. No deployed frontend asset or template includes a hardcoded Supabase endpoint. Legacy function names do not select the provider. |
| No integration found | Procfile, railway.toml, requirements, bundled JavaScript, email_utils.py and the WhatsApp reply thread contain no additional Supabase startup, scheduler or background dependency. No repository configuration establishes what is configured outside Git. |

## Decision

NO-GO pending a clean final report, reconciliation of general migration
evidence, the nine live reference checks, verification of configured endpoints,
private access and fresh uploads on a production-like staging deployment
without Supabase variables, and an independent tested recovery path. Keep
production credentials, originals and manifests intact throughout the audit.
