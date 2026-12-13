"""Read-only discovery for the historical profile bucket. No Flask startup."""
from collections import defaultdict
import hashlib
import io
import json
import os
import re
from urllib.parse import unquote, urlsplit

from PIL import Image
import sqlalchemy as sa

from migrate_media import FIELDS, download

BUCKET = "student-profile-images"
SLIDE = "lesson_slide"
COLUMNS = {"image_url", "activity_json"}
IMAGE_FIELDS = {"image", "image_bw", "image_color", "image_url", "base_image_url",
                "background_image_url", "container_image_url", "left_background_image_url",
                "left_fish_image_url", "left_group_image_url", "left_object_image_url",
                "right_fish_image_url", "right_group_image_url", "right_object_image_url",
                "tank_image_url"}
LEGACY = re.compile(r"lesson-(\d+)/slide-(\d+|temp|new)/(?:[a-f0-9]{32}_\d{8}_\d{6}|"
                    r"\d{20}-[a-f0-9]{10}-[\w.-]+)\.(?:png|jpe?g|webp)", re.I)
COLOR = re.compile(r"grade-[\w.-]+/module-\d+/chapter-\d+/select-color/(\d+|temp)/[\w.-]+-(?:bw|color)\.png")
SENSITIVE = re.compile(r"(?:photo|avatar|profile_image|proof|receipt|attachment|document|signature|identity|private_media|media_url|file_url|_url(?:_|$))", re.I)


def digest(value):
    if isinstance(value, str):
        value = value.encode()
    return hashlib.sha256(value).hexdigest()


def prefix():
    origin = os.environ["SUPABASE_URL"].strip().rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.hostname or parsed.netloc != parsed.hostname:
        raise ValueError("Invalid source")
    if parsed.path or parsed.query or parsed.fragment:
        raise ValueError("Invalid source")
    return origin + "/storage/v1/object/public/" + BUCKET + "/"


def provenance(path, lesson, slide):
    match = LEGACY.fullmatch(path)
    if match and match[1] == str(lesson) and match[2] in (str(slide), "temp", "new"):
        return "lesson"
    match = COLOR.fullmatch(path)
    if match and match[1] in (str(slide), "temp"):
        return "select-color"
    return None


def image_info(data, path):
    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as image:
        if image.width * image.height > 16000000 or getattr(image, "n_frames", 1) != 1:
            raise ValueError("Unsafe preview")
        ext = path.rsplit(".", 1)[-1].lower()
        if image.format.lower() != {"jpg": "jpeg"}.get(ext, ext):
            raise ValueError("Unexpected format")
        image.load()
        if image.getexif() or any(k.lower() in {"xmp", "comment", "xml:com.adobe.xmp"} for k in image.info):
            raise ValueError("Embedded metadata requires separate review")
        return dict(sha256=digest(data), size=len(data), width=image.width, height=image.height,
                    format=image.format)


def unique_dict(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def image_values(node, field=None):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from image_values(value, key)
    elif isinstance(node, list):
        for value in node:
            yield from image_values(value, field)
    elif isinstance(node, str) and field in IMAGE_FIELDS:
        yield node


def selected_columns(conn):
    inspector = sa.inspect(conn)
    columns = {name: set(fields.split()) for name, fields in FIELDS.items()}
    columns[SLIDE].add("lesson_id")
    # Include legacy aliases and other sensitive URL/path columns even outside FIELDS.
    for name in inspector.get_table_names():
        for col in inspector.get_columns(name):
            if isinstance(col["type"], (sa.String, sa.JSON)) and SENSITIVE.search(col["name"]):
                columns.setdefault(name, set()).add(col["name"])
    return columns


def normalized(text):
    text = re.sub(r"\\u([a-fA-F0-9]{4})", lambda m: chr(int(m[1], 16)), text)
    return unquote(unquote(text.replace(r"\/", "/")))


def audit_outside(table, field, row_id, text):
    """Classify the #495 out-of-scope references without resolving or fetching them."""
    if field.endswith("_json"):
        urls = re.findall(r'"((?:https?://|/static/|data:)[^"]*)"', text.replace(r"\/", "/"), re.I)
    else:
        urls = [text]
    for url in urls:
        if "/storage/v1/" in url.lower() or url.startswith("/media/"):
            continue
        url = url.strip().lower()
        if url.startswith("data:"):
            kind = "inline"
        elif url.startswith(("https://", "http://", "//")):
            kind = "external"
        elif url.startswith(("/", "./", "../", "static/")):
            kind = "local"
        else:
            kind = "other"
        print(json.dumps(dict(audit=kind, table=table, column=field, record_id=row_id,
                              action="unchanged")))


def snapshot(conn, lock=False, audit=False):
    columns = selected_columns(conn)
    if lock and conn.dialect.name == "postgresql":
        # Short final critical section only. No network I/O while writes are blocked.
        quoted = [conn.dialect.identifier_preparer.quote(n) for n in sorted(columns)]
        conn.exec_driver_sql("LOCK TABLE " + ", ".join(quoted) + " IN SHARE ROW EXCLUSIVE MODE NOWAIT")
    source = prefix()
    pattern = re.compile(re.escape(source) + r'([\w./-]+)(?="|$)')
    values, other = {}, []
    objects = defaultdict(lambda: {"refs": [], "blocked": set()})
    for name, fields in sorted(columns.items()):
        selected = sorted(fields)
        if name == SLIDE or (audit and name in FIELDS):
            selected.append("id")
        table = sa.table(name, *(sa.column(f) for f in selected))
        for row in conn.execute(sa.select(table)).mappings():
            for field in sorted(fields - {"lesson_id"}):
                text = row[field]
                if not text:
                    continue
                if not isinstance(text, str):
                    text = json.dumps(text)
                if audit and field in FIELDS.get(name, "").split():
                    audit_outside(name, field, row["id"], text)
                if name != SLIDE or field not in COLUMNS:
                    other.append(normalized(text))
                    continue
                sid, lesson = row["id"], row["lesson_id"]
                values[sid, field] = text
                if field == "activity_json":
                    try:
                        allowed = list(image_values(json.loads(text, object_pairs_hook=unique_dict)))
                    except (ValueError, RecursionError):
                        allowed = []
                else:
                    allowed = [text]
                paths = pattern.findall(text)
                for path in sorted(set(paths)):
                    obj = objects[path]
                    url = source + path
                    count = paths.count(path)
                    obj["refs"].append([sid, lesson, field, digest(text), count])
                    if not provenance(path, lesson, sid):
                        obj["blocked"].add("unknown-or-private-provenance")
                    if allowed.count(url) != count or text.count(url) != count:
                        obj["blocked"].add("unsupported-context")
                    if field == "activity_json" and text.count(json.dumps(url)) != count:
                        obj["blocked"].add("noncanonical-json")
    for path, obj in objects.items():
        obj["refs"].sort()
        if any(path in text for text in other):
            obj["blocked"].add("private-or-other-reference")
        # Reject aliases, signed versions or embedded references outside matched tokens.
        for text in values.values():
            if path in normalized(text.replace(source + path, "")):
                obj["blocked"].add("unbound-reference")
        obj["blocked"] = sorted(obj["blocked"])
    return dict(objects), values


def read_snapshot(engine, audit=False):
    with engine.connect() as conn, conn.begin():
        if conn.dialect.name == "postgresql":
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return snapshot(conn, audit=audit)


def inventory(engine):
    objects, _ = read_snapshot(engine, audit=True)
    eligible = []
    for path, info in sorted(objects.items()):
        if not info["blocked"]:
            try:
                meta = image_info(download(prefix() + path), path)
            except Exception:
                info["blocked"].append("unavailable-or-invalid-image")
            else:
                eligible.append(dict(source=prefix() + path, refs=info["refs"], metadata=meta))
        print(json.dumps(dict(object_id=digest(path)[:16], references=sum(r[4] for r in info["refs"]),
                              blocked=info["blocked"], eligible=not info["blocked"])))
    references = sum(ref[4] for info in objects.values() for ref in info["refs"])
    print(json.dumps(dict(unique_objects=len(objects), references=references, eligible=len(eligible),
                          unresolved=len(objects)-len(eligible), ready=False)))
    return eligible
