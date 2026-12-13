"""Post-migration audit. No Flask startup, writes, object listing or signed URLs."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import unquote

from botocore.exceptions import ClientError
from cryptography.fernet import InvalidToken
from PIL import Image
import sqlalchemy as sa

import lesson_inventory as inv
import media_storage as media
import migrate_media as general
import reviewed_media as reviewed

ROOT = Path(__file__).resolve().parent
HEX = re.compile("[a-f0-9]{64}")
EXPECTED = (137, 147, 56, 55)
REMAINING = {
    ("lesson", 3, "thumbnail_url"),
    *(("question", i, "image_url") for i in (20, 30, 31, 32, 33, 34)),
    ("question", 34, "drag_container_image_url"),
    ("chapter_learning_content", 1, "content_url"),
}


def leaves(value, path=()):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from leaves(child, path + (key,))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from leaves(child, path + (index,))
    if not isinstance(value, (list, dict)) or not value:
        yield path, value


def slots(field, text):
    if field.endswith("_json"):
        return dict(leaves(json.loads(text, object_pairs_hook=inv.unique_dict)))
    return {(): text}


def validate(backup):
    """Reconstruct the signed changes from the approved sources, hashes and counts."""
    require = reviewed.require
    changes, items = backup["changes"], backup["items"]
    require(items and changes)
    originals, expected, lessons, hashes, positions = {}, {}, {}, {}, {}
    for sid, field, before, after in changes:
        key = (sid, field)
        require(type(sid) is int and field in inv.COLUMNS and key not in originals)
        originals[key] = before
        expected[key] = after
    rebuilt = originals.copy()
    for item in items:
        source, dest, meta = item["source"], item["destination"], item["metadata"]
        require(re.fullmatch(r"lesson-images/[0-9a-f]{32}\.(jpg|png|webp)", dest))
        require(media.valid_key(dest) and dest not in hashes)
        require(HEX.fullmatch(meta["destination_sha256"]) and HEX.fullmatch(meta["source_sha256"]))
        require(item["refs"] and source.startswith("https://"))
        hashes[dest] = meta["destination_sha256"]
        for sid, lesson, field, digest, count in item["refs"]:
            key = (sid, field)
            require(lessons.setdefault(sid, lesson) == lesson)
            require(inv.digest(originals[key]) == digest and type(count) is int and count > 0)
            paths = [p for p, v in slots(field, originals[key]).items() if v == source]
            require(len(paths) == count)
            target = media.PREFIX + dest
            for path in paths:
                require((key, path) not in positions)
                positions[key, path] = target
            old, new = (json.dumps(source), json.dumps(target)) if field == "activity_json" else (source, target)
            require(rebuilt[key].count(old) == count)
            rebuilt[key] = rebuilt[key].replace(old, new)
    require(rebuilt == expected and {key for key, _ in positions} == set(expected))
    parsed = {key: slots(key[1], text) for key, text in expected.items()}
    require(all(parsed[key].get(path) == url for (key, path), url in positions.items()))
    return hashes, expected, positions, lessons


def storage_error(exc):
    if isinstance(exc, ClientError):
        code = exc.response["Error"]["Code"]
        if code in {"NoSuchKey", "NotFound", "404"}:
            return "missing"
        if code in {"AccessDenied", "403", "InvalidAccessKeyId", "SignatureDoesNotMatch"}:
            return "access-denied"
    return "read-error"


def check_object(key, checksum):
    try:
        client, bucket = media.storage()
        response = client.get_object(Bucket=bucket, Key=key)
        digest = sha256()
        with response["Body"] as body:
            while chunk := body.read(256 * 1024):
                digest.update(chunk)
        return "verified" if digest.hexdigest() == checksum else "checksum-mismatch"
    except Exception as exc:
        return storage_error(exc)


def database_snapshot(engine):
    values, lessons = {}, {}
    with engine.connect() as conn, conn.begin():
        if conn.dialect.name == "postgresql":
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        for name, fields in general.FIELDS.items():
            columns = ["id", *fields.split()]
            if name == inv.SLIDE:
                columns.append("lesson_id")
            table = sa.table(name, *(sa.column(c) for c in columns))
            for row in conn.execute(sa.select(table)).mappings():
                if name == inv.SLIDE:
                    lessons[row["id"]] = row["lesson_id"]
                for field in fields.split():
                    if row[field]:
                        values[name, row["id"], field] = row[field]
    return values, lessons


def supabase_hint(text):
    text = inv.normalized(text).lower()
    origin = os.getenv("SUPABASE_URL", "").strip().rstrip("/").lower()
    return any(token in text for token in (".supabase.co", ".supabase.in", "/storage/v1/")) or bool(
        origin and origin in text)


def remaining_status(value):
    if not value:
        return "missing"
    if supabase_hint(value):
        return "supabase-reference"
    if value.startswith(("https://", "http://", "//")):
        return "external-unverified"
    # Never fetch URLs from rows. Check only known repository assets on disk.
    path = unquote(value.split("?", 1)[0].split("#", 1)[0]).lstrip("/")
    if path.startswith("static/"):
        relative = path
    elif path.startswith("assets/"):
        relative = "build/web/" + path
    else:
        return "unknown-location"
    if ".." in relative.split("/") or "\\" in relative:
        return "invalid-local-path"
    file = ROOT / relative
    if not file.resolve().is_relative_to(ROOT) or not file.is_file():
        return "local-missing"
    try:
        with Image.open(file) as img:
            img.verify()
        with Image.open(file) as img:
            img.load()
        baseline = json.loads((ROOT / "docs/media-baseline.json").read_text())
        if baseline.get(relative) != sha256(file.read_bytes()).hexdigest():
            return "local-untracked-or-changed"
        return "local-tracked-image"
    except Exception:
        return "local-unreadable"


def replacement(old, new, compare):
    """Only accept substitutions the general migration could actually have made."""
    if not isinstance(old, str) or not isinstance(new, str) or not new.startswith(media.PREFIX):
        return "unexpected-field-edit"
    origin = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9-]+\.supabase\.co", origin):
        return "origin-unverified"
    match = re.fullmatch(re.escape(origin) + r"/storage/v1/object/public/([\w-]+)/([\w./-]+)", old)
    if not match or any(seg in ("", ".", "..") for seg in match[2].split("/")):
        return "unexpected-field-edit"
    folder = match[1]
    if folder in media.PRIVATE:
        return "private-replacement"
    if folder == os.getenv("SUPABASE_BUCKET", "").strip():
        folder = "lesson-images"
    ext = match[2].rsplit(".", 1)[-1].lower()
    key = new[len(media.PREFIX):]
    if (folder not in media.PUBLIC or not media.valid_key(key) or
            not re.fullmatch(re.escape(folder) + r"/[a-f0-9]{64}\." + re.escape(ext), key)):
        return "unexpected-field-edit"
    if not compare:
        return "general-pattern-only"
    try:
        digest = inv.digest(general.download(old))
    except Exception:
        return "general-source-unavailable"
    return "general-source-match" if key == f"{folder}/{digest}.{ext}" else "general-source-mismatch"


def audit(engine, plan, compare=False, baseline=EXPECTED, remaining=REMAINING, *,
          reconcile=False, historical_engine=None, probe=False):
    result = {"status": "incomplete", "manifest": "unchecked"}
    if not HEX.fullmatch(plan):
        return dict(result, manifest="invalid-plan")
    try:
        reviewed.cipher()
    except (KeyError, ValueError):
        return dict(result, manifest="review-key-configuration")
    try:
        backup = reviewed.manifest("rollback-" + plan)
    except InvalidToken:
        return dict(result, manifest="authentication-failed")
    except (KeyError, ValueError):
        return dict(result, manifest="configuration-or-context-error")
    except Exception as exc:
        return dict(result, manifest=storage_error(exc))
    try:
        hashes, expected, positions, lessons = validate(backup)
    except Exception:
        return dict(result, manifest="invalid-structure-or-bindings")
    result["manifest"] = "authenticated"
    objects = Counter(check_object(k, h) for k, h in hashes.items())
    result["reviewed_objects"] = objects
    try:
        values, current_lessons = database_snapshot(engine)
    except Exception:
        return dict(result, database="snapshot-failed")
    if reconcile:
        from media_reconciliation import reconcile as summarize, question_path, external
        historical = None
        if historical_engine is not None:
            try:
                historical, _ = database_snapshot(historical_engine)
            except Exception:
                return dict(result, historical="snapshot-failed")
        result["reconciliation"] = summarize(values, expected, historical, slots, baseline)
        result["question_20"] = question_path(values.get(("question", 20, "image_url")), ROOT)
        result["external"] = {
            "lesson_3": external(values.get(("lesson", 3, "thumbnail_url")), probe),
            "chapter_content_1": external(values.get(("chapter_learning_content", 1, "content_url")), probe),
        }
    fields, refs, changes, problems = Counter(), Counter(), Counter(), Counter()
    actual, content_keys, general_fields = {}, set(), set()
    reviewed_urls = {media.PREFIX + k for k in hashes}
    for loc, text in values.items():
        name, rid, field = loc
        if supabase_hint(text):
            problems["remaining-supabase-fields"] += 1
        try:
            parsed = slots(field, text)
        except (ValueError, RecursionError, TypeError):
            problems["invalid-json-fields"] += 1
            continue
        if name == inv.SLIDE:
            actual[rid, field] = parsed
        for path, value in parsed.items():
            if not isinstance(value, str) or not value.startswith(media.PREFIX):
                continue
            key = value[len(media.PREFIX):]
            if not media.valid_key(key):
                problems["invalid-media-key"] += 1
                continue
            folder, filename = key.split("/")
            if general.PRIVATE_FIELDS.get(field) != (folder if folder in media.PRIVATE else None):
                problems["privacy-category-mismatch"] += 1
            if value in reviewed_urls:
                if name != inv.SLIDE or positions.get(((rid, field), path)) != value:
                    problems["unexpected-reviewed-reference"] += 1
            elif HEX.fullmatch(filename.split(".")[0]):
                content_keys.add(key)
                general_fields.add(loc)

    for (key, path), target in positions.items():
        if key[0] not in current_lessons:
            refs["missing-row"] += 1
        elif current_lessons[key[0]] != lessons[key[0]]:
            refs["lesson-changed"] += 1
        elif key not in actual:
            refs["missing-or-invalid-field"] += 1
        elif path not in actual[key]:
            refs["missing-position"] += 1
        elif actual[key][path] != target:
            refs["altered"] += 1
        else:
            refs["verified"] += 1

    for key, after in expected.items():
        if values.get((inv.SLIDE, *key)) == after:
            fields["exact"] += 1
            continue
        fields["whole-field-different"] += 1
        if key not in actual:
            continue
        old, now = slots(key[1], after), actual[key]
        differences = 0
        for path in old.keys() | now.keys():
            if path in old and path in now and type(old[path]) is type(now[path]) and old[path] == now[path]:
                continue
            differences += 1
            if (key, path) not in positions:
                changes[replacement(old.get(path), now.get(path), compare)] += 1
        if differences == 0:
            fields["serialization-only"] += 1

    general_objects = Counter(check_object(k, k.split("/")[1].split(".")[0]) for k in content_keys)
    targets = []
    for loc in sorted(remaining):
        state = remaining_status(values.get(loc))
        targets.append(dict(table=loc[0], record_id=loc[1], column=loc[2], state=state))
        if state not in {"local-tracked-image", "external-unverified"}:
            problems["remaining-reference-" + state] += 1
    observed = (len(hashes), len(positions), len(content_keys), len(general_fields))
    for label, want, have in zip(("reviewed-objects", "reviewed-references", "general-keys", "general-fields"),
                                 baseline, observed):
        if have != want:
            problems[label + "-count-difference"] += 1
    result.update(reviewed_references=refs, reviewed_fields=fields, other_changes=changes,
                  reviewed_objects_expected=len(hashes), reviewed_references_expected=len(positions),
                  general_unique_keys=len(content_keys), remaining_counts=Counter(r["state"] for r in targets),
                  strict_field_match=not fields["whole-field-different"],
                  general_objects=general_objects, general_fields=len(general_fields),
                  general_historical_manifest=False, remaining=targets, issues=problems)
    failed = (objects["verified"] != len(hashes) or refs["verified"] != len(positions)
              or general_objects["verified"] != len(content_keys) or problems
              or any(reason != "general-source-match" for reason in changes))
    if reconcile and any(result["reconciliation"]["diagnostics"].values()):
        failed = True
    result["status"] = "investigate" if failed else "mapped-integrity-verified"
    result["decommission"] = "manual-review-required"
    return result


def readonly_engine(url):
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
    reviewed.require(url.startswith(("postgresql+psycopg://", "postgresql+psycopg2://")))
    return sa.create_engine(url, hide_parameters=True, connect_args={"options": "-c default_transaction_read_only=on"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--compare-overlap", action="store_true",
                        help="Also GET original public Supabase assets in changed reviewed fields")
    parser.add_argument("--reconcile", action="store_true", help="Group keys and audit outstanding assets")
    parser.add_argument("--historical", action="store_true", help="Include isolated PRE_GENERAL_DATABASE_URL")
    parser.add_argument("--probe-youtube", action="store_true", help="Only HEAD known YouTube endpoints")
    args = parser.parse_args()
    try:
        url = os.environ["DATABASE_URL"]
        engine = readonly_engine(url)
        historical = None
        if args.historical:
            historical = readonly_engine(os.environ["PRE_GENERAL_DATABASE_URL"])
            reviewed.require(historical.url != engine.url)
        result = audit(engine, args.plan, args.compare_overlap,
                       reconcile=args.reconcile or args.historical or args.probe_youtube,
                       historical_engine=historical, probe=args.probe_youtube)
        host = (engine.url.host or "").lower()
        result["database_supabase_hostname"] = any(x in host for x in (".supabase.co", ".supabase.com"))
        result["railway_upload_settings_present"] = all(os.getenv(k, "").strip() for k in (
            "AWS_ENDPOINT_URL", "AWS_S3_BUCKET_NAME", "AWS_DEFAULT_REGION",
            "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"))
    except Exception:
        result = {"status": "incomplete", "error": "configuration-or-audit-failure"}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "mapped-integrity-verified" else 1


if __name__ == "__main__":
    sys.exit(main())
