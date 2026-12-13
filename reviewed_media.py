"""Isolated exception workflow. The general migration policy stays fail-closed."""
import argparse
import base64
import json
import os
import re
import secrets
import sys
import time

from botocore.exceptions import ClientError
from cryptography.fernet import Fernet
import sqlalchemy as sa

import lesson_inventory as inv
from lesson_images import EXTENSIONS, PIPELINE, sanitize
import media_storage as media
from migrate_media import migrate


def require(condition):
    if not condition:
        raise ValueError("Review validation failed")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def cipher():
    secret = os.environ["MEDIA_REVIEW_KEY"]
    require(len(secret) >= 32 and secret != os.getenv("SECRET_KEY"))
    return Fernet(base64.urlsafe_b64encode(bytes.fromhex(inv.digest(secret))))


def read(key, optional=False):
    client, bucket = media.storage()
    try:
        response = client.get_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        if optional and exc.response["Error"]["Code"] in {"NoSuchKey", "404"}:
            return None
        raise
    with response["Body"] as body:
        return body.read()


def create(key, data, content_type="application/octet-stream"):
    client, bucket = media.storage()
    client.put_object(Bucket=bucket, Key=key, Body=data, ContentType=content_type, IfNoneMatch="*")


def manifest(key, value=None, optional=False):
    # Bind encrypted records to their purpose, bucket and key to prevent substitution.
    path = "_slis_review/v1/" + key
    context = [media.storage()[1], path]
    box = cipher()
    if value is not None:
        create(path, box.encrypt(canonical([context, value])))
    data = read(path, optional)
    if data is None:
        return None
    stored, payload = json.loads(box.decrypt(data))
    require(stored == context and (value is None or payload == value))
    return payload


def new_review(items):
    require(items)
    batch = secrets.token_hex(16)
    for item in items:
        ext = EXTENSIONS[item["metadata"]["format"]]
        item["destination"] = f"lesson-images/{secrets.token_hex(16)}.{ext}"
    manifest(batch + "/inventory", dict(pipeline=PIPELINE, expires=int(time.time()) + 7 * 86400, items=items))
    return batch


def batch_items(batch):
    require(re.fullmatch("[0-9a-f]{32}", batch))
    review = manifest(batch + "/inventory")
    require(review.get("pipeline") == PIPELINE and review["expires"] > time.time())
    return review["items"]


def check_refs(item, objects):
    source = item["source"]
    require(source.startswith(inv.prefix()))
    path = source[len(inv.prefix()):]
    require(objects.get(path) == {"refs": item["refs"], "blocked": []})
    key = item["destination"]
    require(key.startswith("lesson-images/") and media.valid_key(key))
    require(key.rsplit(".", 1)[1] == EXTENSIONS[item["metadata"]["format"]])


def checked_bytes(item):
    data = inv.download(item["source"])
    require(inv.digest(data) == item["metadata"]["source_sha256"])
    sanitized, metadata = sanitize(data, item["source"])
    require(metadata == item["metadata"])
    require(inv.digest(sanitized) == item["metadata"]["destination_sha256"])
    return sanitized


def decision_key(batch, index):
    return f"{batch}/decision-{index}"


def approved(engine, batch):
    objects, _ = inv.read_snapshot(engine)
    items = []
    for index, item in enumerate(batch_items(batch)):
        decision = manifest(decision_key(batch, index), optional=True)
        if decision is None or decision == {"reject": item}:
            continue
        require(decision == {"approve": item})
        check_refs(item, objects)
        items.append(item)
    if not items:
        print(json.dumps(dict(approved=0, unresolved=len(objects), ready=False)))
        raise ValueError("No approvals")
    return items, len(objects)


def verify_copy(item):
    # Old rollback records can still be verified but cannot authorize a new copy.
    meta = item["metadata"]
    checksum = meta["destination_sha256"] if "pipeline" in meta else meta["sha256"]
    require(inv.digest(read(item["destination"])) == checksum)


def prepare(engine, batch, mode, expected):
    items, total = approved(engine, batch)
    plan = inv.digest(canonical([batch, items]))
    if mode != "plan":
        require(expected == plan)
    for item in items:
        data = checked_bytes(item)
        key = item["destination"]
        if mode == "copy" and read(key, optional=True) is None:
            create(key, data, media.TYPES[key.rsplit(".", 1)[1]])
        if mode in ("copy", "apply"):
            verify_copy(item)
    print(json.dumps(dict(plan=plan, approved=len(items), unresolved=total-len(items),
                          all_conflicts_approved=len(items) == total, copies_verified=mode != "plan")))
    return items


def build_changes(items, objects, values):
    updated = {}
    for item in items:
        check_refs(item, objects)
        for sid, lesson, field, checksum, count in item["refs"]:
            old = values[sid, field]
            require(inv.digest(old) == checksum)
            text = updated.get((sid, field), old)
            source, target = item["source"], media.PREFIX + item["destination"]
            if field == "activity_json":
                source, target = json.dumps(source), json.dumps(target)
            require(text.count(source) == count)
            updated[sid, field] = text.replace(source, target)
    return [[sid, field, values[sid, field], new] for (sid, field), new in sorted(updated.items())]


def update(conn, changes, reverse=False):
    table = sa.table(inv.SLIDE, sa.column("id"), *(sa.column(c) for c in inv.COLUMNS))
    for sid, field, before, after in changes:
        require(field in inv.COLUMNS)
        if reverse:
            before, after = after, before
        col = table.c[field]
        result = conn.execute(table.update().where(table.c.id == sid, col == before).values({col: after}))
        require(result.rowcount == 1)


def apply(engine, items, plan):
    objects, values = inv.read_snapshot(engine)
    changes = build_changes(items, objects, values)
    backup = {"changes": changes, "items": items}
    key = "rollback-" + plan
    existing = manifest(key, optional=True)
    if existing is None:
        manifest(key, backup)
    else:
        require(existing == backup)
    with engine.begin() as conn:
        current, values = inv.snapshot(conn, lock=True)
        require(build_changes(items, current, values) == changes)
        update(conn, changes)


def restore_or_verify(engine, plan, rollback):
    require(re.fullmatch("[a-f0-9]{64}", plan))
    backup = manifest("rollback-" + plan)
    if rollback:
        with engine.begin() as conn:
            update(conn, backup["changes"], reverse=True)
    else:
        for item in backup["items"]:
            verify_copy(item)
        _, values = inv.read_snapshot(engine)
        for sid, field, _, new in backup["changes"]:
            require(values[sid, field] == new)


def run(args):
    url = os.environ["DATABASE_URL"]
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
    require(url.startswith(("postgresql+psycopg://", "postgresql+psycopg2://")))
    engine = sa.create_engine(url, hide_parameters=True)
    if args.mode in ("inventory", "review"):
        migrate(engine, os.environ["SUPABASE_URL"].strip().rstrip("/"), "diagnose")
        items = inv.inventory(engine)
        if args.mode == "review":
            print("Admin review path /admin/lesson-media/" + new_review(items))
    elif args.mode in ("verify", "rollback"):
        restore_or_verify(engine, args.plan, args.mode == "rollback")
    else:
        items = prepare(engine, args.batch, args.mode, args.plan)
        if args.mode == "apply":
            apply(engine, items, args.plan)
    print(args.mode, "complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices="inventory review plan copy apply verify rollback".split())
    parser.add_argument("--batch", default="")
    parser.add_argument("--plan", default="")
    try:
        run(parser.parse_args())
    except Exception as exc:
        sys.exit(f"Stopped ({type(exc).__name__}). Check settings, review expiry, approvals, hashes and references.")
