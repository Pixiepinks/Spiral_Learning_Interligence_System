"""Read-only inventory. Never emit values derived from arbitrary URL or JSON text."""
from collections import Counter
import json
import re
from urllib.parse import unquote

import sqlalchemy as sa

import media_storage as media


def destination(table, field, private_fields):
    if field in private_fields:
        return private_fields[field]
    if "audio" in field:
        return "lesson-audio"
    return {
        "payment_settings": "payment-assets",
        "subject_master": "subject-images",
        "syllabus_module": "module-images",
        "syllabus_chapter": "chapter-images",
        "lesson": "lesson-images",
        "lesson_slide": "lesson-images",
        "question_images": "question-images",
        "question": "question-images",
    }.get(table, "public-content")


# Inspect standard and nonstandard storage paths even inside malformed JSON.
STORAGE = re.compile(r"/storage/v1/(?:render/image/|object/)?", re.I)
END = re.compile(r"""[\s"'<>\\]""")
KNOWN = media.PRIVATE | media.PUBLIC


def references(value, origin, pattern, alias, intended, is_json):
    # Keep duplicate keys and malformed records visible. Do not reserialize JSON.
    text = value
    if is_json:
        try:
            json.loads(value)
        except (ValueError, RecursionError):
            yield "unknown", ["malformed JSON"]
        text = re.sub(r"\\u([a-fA-F0-9]{4})", lambda m: chr(int(m[1], 16)), value)
    text = text.replace(r"\/", "/")
    matches = list(STORAGE.finditer(text))
    if not is_json and not matches:
        if text.startswith(media.PREFIX):
            if not media.valid_key(text[len(media.PREFIX):]):
                yield "unknown", ["invalid Railway media key"]
        else:
            yield "unknown", ["external, inline or local reference outside migration"]
        return
    if is_json:
        for url in re.findall(r'"((?:https?://|/static/|data:)[^"]*)"', text, re.I):
            if not STORAGE.search(url):
                yield "unknown", ["external, inline or local JSON reference outside migration"]

    # Compare against the deployed planner's exact grammar, including its
    # double-quote/end-of-value terminator, before any escape normalization.
    supported = Counter(m.groups() for m in pattern.finditer(value))
    for index, match in enumerate(matches):
        start = match.start()
        limit = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        end = END.search(text, match.end(), limit)
        tail = text[match.end():end.start() if end else limit]
        route = match.group()
        clean = re.split(r"[?#]", tail, maxsplit=1)[0]
        access, _, remainder = clean.partition("/")
        reasons = []
        if access in ("public", "sign", "authenticated"):
            clean = remainder
        if access == "sign":
            reasons.append("signed URL")
        elif access != "public":
            reasons.append("non-public or unsupported endpoint")
        if route != "/storage/v1/object/":
            reasons.append("unsupported storage route")
        if "?" in tail or "#" in tail:
            reasons.append("query or fragment")
        raw, _, path = clean.partition("/")
        if supported[raw, path]:
            supported[raw, path] -= 1
        else:
            reasons.append("unsupported URL format")
        folder = unquote(raw)
        source = folder if folder in KNOWN else (
            "configured-alias" if folder and folder == alias else "unknown")
        if source == "unknown":
            reasons.append("unknown bucket")
        if folder in media.PRIVATE:
            if intended not in media.PRIVATE:
                reasons.append("Private source in public field")
            elif folder != intended:
                reasons.append("different private category")
        elif intended in media.PRIVATE:
            reasons.append("private field uses another bucket")
        if alias and folder == alias and folder != intended:
            reasons.append("shared legacy bucket setting")
        if start < len(origin) or not text.startswith(origin, start - len(origin)):
            reasons.append("different origin or relative URL")
        if any(part in {"", ".", ".."} for part in unquote(path).split("/")):
            reasons.append("invalid object path")
        if "%" in clean:
            reasons.append("encoded path")
        target = intended if intended in media.PRIVATE else folder
        if alias and target == alias and target not in media.PRIVATE:
            target = "lesson-images"
        if (target in media.PUBLIC and intended in media.PUBLIC and target != intended
                and not is_json):
            reasons.append("different public category")
        if target in KNOWN:
            ext = path.rsplit(".", 1)[-1].lower()
            if not media.valid_key(f"{target}/{'0' * 64}.{ext}"):
                reasons.append("unsupported destination file type")
        if reasons:
            yield source, reasons


def diagnose(engine, origin, fields, private_fields, pattern, alias):
    totals = Counter(records_with_findings=0, conflicting_records=0,
                     conflict_references=0, plan_conflicting_records=0, findings=0, scanned_records=0,
                     scanned_fields=0, missing_columns=0)
    with engine.connect() as conn, conn.begin():
        if conn.dialect.name == "postgresql":
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        inspector = sa.inspect(conn)
        for name, names in fields.items():
            columns = {c["name"] for c in inspector.get_columns(name)} if inspector.has_table(name) else set()
            available = []
            for field in names.split():
                if "id" not in columns or field not in columns:
                    totals["missing_columns"] += 1
                    print(json.dumps(dict(table=name, column=field, reason="missing table, id or column")))
                else:
                    available.append(field)
            if not available:
                continue
            table = sa.table(name, sa.column("id"), *(sa.column(f) for f in available))
            query = sa.select(table).order_by(table.c.id)
            for row in conn.execute(query.execution_options(yield_per=200)).mappings():
                totals["scanned_records"] += 1
                flagged = conflict = plan_conflict = False
                for field in available:
                    value = row[field]
                    if not value:
                        continue
                    totals["scanned_fields"] += 1
                    intended = destination(name, field, private_fields)
                    # Count the precise #494 guard separately from suspicious
                    # references in signed, escaped and foreign URLs.
                    if field not in private_fields:
                        for bucket, path in pattern.findall(value):
                            if bucket in media.PRIVATE and all(
                                part not in {"", ".", ".."} for part in path.split("/")
                            ):
                                plan_conflict = True
                                break
                    issues = references(value, origin, pattern, alias, intended, field.endswith("_json"))
                    for source, reasons in issues:
                        flagged = True
                        totals["findings"] += 1
                        if "Private source in public field" in reasons:
                            conflict = True
                            totals["conflict_references"] += 1
                        print(json.dumps(dict(table=name, column=field, record_id=row["id"] if type(row["id"]) is int else None,
                                              source=source, destination=intended, reasons=reasons)))
                totals["records_with_findings"] += flagged
                totals["conflicting_records"] += conflict
                totals["plan_conflicting_records"] += plan_conflict
    print(json.dumps({"summary": dict(totals), "legacy_bucket_is_private": alias in media.PRIVATE,
                      "schema_complete": totals["missing_columns"] == 0}))
    return totals
