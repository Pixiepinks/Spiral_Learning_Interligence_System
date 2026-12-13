# SLIS media reconciliation and retirement gates

## Read-only evidence

Use the application service console after operator deployment. Keep the original
MEDIA_REVIEW_KEY, Railway bucket references, SUPABASE_URL and original
SUPABASE_BUCKET mapping. Do not run a migration or rollback.

```sh
cd /app
PLAN=9219f5676f1c4228eaa3e23dda488ab7b80a44d5a5d4aed8fd791d84f797fbfe
/app/.venv/bin/python -B final_media.py --plan "$PLAN" --reconcile
```

This authenticates the existing encrypted manifest, checks destination objects,
and reads a repeatable-read snapshot. No web application import or schema
initialization. Nothing is written to the database or bucket. External URL
strings are classified locally. To recheck only known public overlaps and
eligible YouTube headers, use this separate opt-in command.

```sh
/app/.venv/bin/python -B final_media.py --plan "$PLAN" --reconcile --compare-overlap --probe-youtube
```

The known issues still cause exit 1. Read the complete JSON line. No manifest
or incomplete schema means stop. The command never changes the original
baseline or strict rollback criteria. A superseded whole field can legitimately
fail strict equality while its individual reviewed positions still pass.

### How to interpret counts

Production reported 137 approved keys and 147 reviewed positions verified,
four subsequent public source matches across two changed fields and 26 exact
fields. The general migration's `copies` dictionary was keyed by (source URL,
destination category). Its output of 56 pairs across 55 fields is not a count
of object writes. The destination is category/SHA256(bytes).extension.
Different URLs can yield one key only with identical bytes, category and
normalized extension. One URL repeated in many JSON positions contributes
one pair. Identical bytes in different privacy categories remain separate.

44 verified destination keys leave a gap of 12 relative to the reported
pair count. 55 distinct fields imply at least 55 occurrences. Neither fact
proves 12 duplicate sources. The issue counter value 1 denotes one count
discrepancy. Do not suppress it. An empty plan only measures residual
recognizable source links.

* reference_occurrences counts appearances, including repeated positions.
  unique_fields counts table/ID/column triples. Shared groups use report-local
  ordinals, never object names. Counts exclude malformed or misclassified
  keys, which are flagged separately. The parent report checks integrity
  and gives missing, denied, read-error and checksum-mismatch counts.
* recovered_source_target_pairs counts distinct eligible historical pairs
  from the authenticated reviewed after-images or supplied isolated snapshot.
  Four verified occurrences need not represent four distinct sources.
  distinct_pair_collapses counts extra distinct source pairs sharing a key
  at matched positions. This is mapping evidence, not a historical checksum.
* complete_structural_mapping requires a supplied snapshot, matching counts,
  agreement with reviewed after-images, no incomplete or inconsistent mapping
  and coverage at every destination position. New edits, moved array elements,
  and renamed sources need manual investigation. No historical general hash
  manifest was created. New Railway uploads with random 32-character names
  do not participate in these content-addressed totals.

### Optional independent reconstruction

Search backup history for a snapshot between the two applies. Restore only
in an isolated recovery environment. Supply a read-only PRE_GENERAL_DATABASE_URL
for that restored snapshot. Use a distinct current-state clone as DATABASE_URL
and a read-only storage identity. Never attach the historical database to
the live application. The command does not perform a restore.

```sh
/app/.venv/bin/python -B /app/final_media.py --plan 9219f5676f1c4228eaa3e23dda488ab7b80a44d5a5d4aed8fd791d84f797fbfe --reconcile --historical
```

For full proof, compare every original in a protected timestamped source
export to its current destination digest and category, respecting extensions.
Retain a signed internal record of the mapping, including exceptions, separate
from logs. Current source bytes alone cannot prove the historical bytes.
If no snapshot exists, retain the uncertainty. Require a content owner to
inspect every general field and repeated group, check media against curriculum
and private ownership, resolve every mismatch and approve an explicit risk
exception with the data owner. Establish a new independently backed up
baseline of references and digests. Never describe that as historical proof.

## Question 20 and external links

The question_20 result reports a case-sensitive path for a known tracked
asset or recognized numeric question filename. For unknown filenames it
gives a path digest and safe tracked candidates. Inspect only that image
field in a restricted administrator session if more detail is necessary.
Never post raw records or signed URLs. The question renderer adds a leading
slash to relative names. Flask serves /static from static/ and other packaged
assets from build/web. The SPA fallback can return HTML with status 200 for
missing paths. Confirm image decoding and actual content type.

At main 2f1219d, all 499 fetched branches showed nine tracked question PNGs.
No deleted question asset or q20 filename was found. G1_A1_basket.png is
case-sensitive. No matching filename establishes ownership. No database
backup or previous container filesystem was available here. GitHub returned
no release bundles or Actions artifacts. Deployment metadata alone cannot
recover runtime uploads. The old question upload helper wrote generated
question_TIMESTAMP_RANDOM files to the container. Other handlers used the
question-images bucket. Inspect retained deployment exports, old storage
inventories, curriculum source files and authorized backups by exact path
or digest. Never redeploy an old release to recover a file.

If a case/path issue is confirmed, verify the candidate with the curriculum
owner before a separate path correction or restoring the exact tracked path.
If the original is recovered, document its digest, ownership and visual match.
Use a reviewed asset PR for public repository-safe media or separately
authorize a conditional one-record repair to a verified Railway object.
Preserve the prior reference and verify question 20 with a student account.
Without evidence, leave the record unchanged.

Lesson 3 is a thumbnail slot. Chapter content 1 can be a video or link.
The optional probe reconstructs a canonical YouTube oEmbed or YouTube
thumbnail URL only from validated IDs. It sends HEAD without following
redirects, cookies or database query strings. Other hosts are not contacted.
Header availability cannot prove playback, licensing, durability or absence
of indirect dependencies. Inspect actual rendering in an authorized browser,
including redirect chains, CSP, embedded requests, expiry and provider terms.
Reject Supabase dependencies or expiring links. Keep authorized third-party
video embeds when playback and licensing permit. Prefer first-party Railway
hosting for owned thumbnails. Obtain rights before copying any third-party asset.

## Staging acceptance record

Record build revision, test date, operator, outcome and redacted evidence
for each item. Use isolated PostgreSQL, a private test bucket and synthetic
accounts. Disable outbound messaging and avoid real payments. Do not alter
production configuration.

- [ ] Start with all SUPABASE_* variables absent. Verify /healthz, homepage,
      login and application logs. Restart again after the uploads below.
- [ ] Log in and out as student A, student B, parent, teacher and administrator.
      Test invalid passwords and confirm role boundaries after logout.
- [ ] Confirm reviewed images and ordinary lesson images, both language audio
      tracks, replay, seeking, image-based questions and Question 20.
- [ ] Finish a drag/drop and a colouring activity. Confirm score, retry,
      reload and progress. Check browser console, image decoding, canvas
      permissions and audio range responses.
- [ ] Exercise every upload below. Verify first-party /media/ references,
      private bucket objects, correct content type, content and display after
      a restart. Check URLs do not point to the old origin or local disk.
- [ ] Check fresh signed GETs succeed and expired links fail after the configured
      lifetime. Fetch via SLIS again to obtain a fresh link. Do not save tokens.
- [ ] Profile and proof routes must deny anonymous and student B requests for
      A's objects. Confirm A and authorized administrator access, no shared
      caching and no direct public bucket access. Check manifest prefix denial.
- [ ] Deny test bucket writes, then remove both bucket selectors in Railway
      staging. Expect explicit errors, unchanged existing links and no legacy
      writes. Test with mocked Supabase credentials and network recording.
      The Railway marker safeguard depends on RAILWAY_SERVICE_ID or
      RAILWAY_ENVIRONMENT_ID. Outside Railway with no selectors or markers,
      legacy handlers still exist. Check every deployment environment.
- [ ] Observe browser, application and provider traffic during a full learning
      cycle. Verify no direct or indirect Supabase traffic.

| # | Upload path | Expected category |
|---|---|---|
| 1 | Standard question | question-images |
| 2 | Analysis worksheet | question-images |
| 3 | Picture choice | question-images |
| 4 | Admin student portrait | student-profile-images |
| 5 | Payment QR | payment-assets |
| 6 | Payment receipt | payment-proofs |
| 7 | Lesson slide | lesson-images |
| 8 | Activity item | lesson-images |
| 9 | Select-and-colour variants | lesson-images |
| 10 | Instruction MP3 | lesson-audio |
| 11 | Student portrait or camera | student-profile-images |
| 12 | Subject | subject-images |
| 13 | Module | module-images |
| 14 | Chapter | chapter-images |

## Independent backup and disaster recovery drill

1. Agree recovery point and recovery time targets, retention and responsible
   operators. Quiesce writes for a consistent database and object snapshot.
   Record revision, time, schema version, bucket identity and region privately.
2. Retain a provider PostgreSQL snapshot plus an encrypted portable custom
   format pg_dump from a restricted backup account. Use a password manager
   or protected pg_service configuration. Validate with pg_restore --list
   in a restricted environment. Hash the export. Preserve required extensions,
   grants and role definitions separately. Keep sensitive output out of logs.
3. Using read-only source credentials, make an encrypted independent copy
   of every object and all pages of the key inventory including private
   prefixes, audio and _slis_review/v1 inventory, decisions and rollback
   manifests. Preserve exact keys, content types, size and versions where
   available. Never use delete synchronization. Compute SHA-256 of every
   source and restored byte stream. Reconcile counts and metadata. Keep
   the inventory encrypted and access-controlled. Do not rely on ETags.
4. Keep immutable copies in a separate security account with retention,
   access logging and a second location. Escrow MEDIA_REVIEW_KEY and its
   version history, backup encryption keys, SECRET_KEY and configuration
   separately with restricted dual-control access. Reissue service credentials
   during recovery. Protect originals and historical sources under retention
   policy. Capture the exact Question 20 asset separately when recovered.
5. Restore to a new isolated PostgreSQL instance, private object store and
   matching application build. Block production endpoints and Supabase.
   Restore grants and data before application startup. Validate counts,
   constraints and learning progress. Never import app.py for read-only
   inspection because it performs startup schema work.
6. The encrypted manifests authenticate the original bucket name and key.
   Preserve those values. Use a disconnected compatible object store with
   the same logical bucket name for the drill or a separately validated
   offline verifier for the original context. Do not rewrite or bypass
   manifest checks. If the name cannot be reproduced, keep recovery pending.
7. Run the read-only verifier and compare all hashes and reference positions
   to the independently captured post-migration baseline. Old overlap URLs
   cannot be refetched offline. Preserve the prior comparison report. Execute
   all staging checks above, including the second restart, with Supabase
   blocked. Do not run migration apply or rollback. Record actual recovery time,
   data loss, exceptions and owner sign-off. Repeat regularly and after changes.

## Gates

**Disable production credentials only after** the 12-pair gap is proven or
formally risk-accepted with complete current-state evidence, Question 20 and
external links are resolved, staging and restart checks pass, all deployments
fail closed and the independent restore succeeds. Require explicit change
approval, escrow current configuration, monitor errors and retain the ability
to reinstate it. Disabling credentials alone does not disable public URLs.

**Decommission only after** credential-free production operates through an
agreed observation period with no Supabase traffic, all consumers and
scheduled jobs are accounted for, privacy and retention obligations are met,
owners approve the loss of legacy rollback availability and an independent
recovery exercise succeeds. The legacy rollback would restore Supabase URLs.
It is not an independent recovery mechanism. Require separate authorization
for any service shutdown or deletion.
