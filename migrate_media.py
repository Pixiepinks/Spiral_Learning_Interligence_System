"""Run directly in the Railway web service. No app import or startup migrations."""
import argparse
import os
import re
import sys
from urllib.parse import urlsplit

import requests
import sqlalchemy as sa

import media_storage as media

FIELDS = {
    "student": "profile_image_url",
    "payment_settings": "qr_code_url",
    "subscription_payments": "proof_url",
    "subject_master": "image_si_url image_en_url",
    "syllabus_module": "image_si_url image_en_url",
    "syllabus_chapter": "chapter_image_url",
    "lesson": "thumbnail_url",
    "lesson_slide": "image_url audio_url instruction_audio_si_url instruction_audio_en_url activity_json",
    "question_images": "image_url",
    "question": "image_url drag_container_image_url drag_items_json drag_groups_json tap_areas_json",
    "chapter_learning_content": "content_url",
}
PRIVATE_FIELDS = {"profile_image_url": "student-profile-images", "proof_url": "payment-proofs"}
LIMIT = 10 * 1024 * 1024


def download(url):
    # Only public URLs at the exact configured origin. Never forward service-role credentials.
    with requests.get(url, stream=True, timeout=(5, 30), allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("Source unavailable")
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > LIMIT:
                raise ValueError("Source too large")
        return bytes(data)


def migrate(engine, origin, mode):
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username:
        raise ValueError("Invalid Supabase origin")
    prefix = origin + "/storage/v1/object/public/"
    pattern = re.compile(re.escape(prefix) + r'([\w-]+)/([\w./-]+)(?="|$)')
    if mode == "diagnose":
        from media_diagnostics import diagnose
        return diagnose(engine, origin, FIELDS, PRIVATE_FIELDS, pattern,
                        os.getenv("SUPABASE_BUCKET", "").strip())
    copies, changes = {}, []
    metadata = sa.MetaData()
    with engine.connect() as conn:
        for name, fields in FIELDS.items():
            table = sa.Table(name, metadata, autoload_with=conn, resolve_fks=False)
            for field in fields.split():
                col = table.c[field]
                rows = conn.execute(sa.select(table.c.id, col).where(col.contains(prefix)))
                for row_id, value in rows:
                    def replace(match):
                        folder, path = match.groups()
                        if any(part in ("", ".", "..") for part in path.split("/")):
                            raise ValueError("Invalid source path")
                        if folder == os.getenv("SUPABASE_BUCKET", "").strip() and folder not in media.PRIVATE:
                            folder = "lesson-images"
                        target = PRIVATE_FIELDS.get(field, folder)
                        if target in media.PRIVATE and field not in PRIVATE_FIELDS:
                            raise ValueError("Private source in public field")
                        if folder not in media.PUBLIC | media.PRIVATE:
                            raise ValueError("Unknown source bucket")
                        source = match.group()
                        cache_key = (source, target)
                        if cache_key not in copies:
                            copies[cache_key] = ("<planned>" if mode == "plan" else
                                                 media.copy_verified(target, path, download(source)))
                        return copies[cache_key]

                    new = pattern.sub(replace, value)
                    if prefix in new:
                        raise ValueError("Unrecognized URL format")
                    changes.append((table, row_id, col, value, new))
    if mode == "apply":
        # Compare the original value to avoid losing edits made during the copy.
        with engine.begin() as conn:
            for table, row_id, col, old, new in changes:
                result = conn.execute(table.update().where(table.c.id == row_id, col == old)
                                      .values({col: new}))
                if result.rowcount != 1:
                    raise RuntimeError("Concurrent edit")
    print(f"{mode}: {len(copies)} media objects, {len(changes)} fields")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["diagnose", "plan", "copy", "apply"], default="plan")
    args = parser.parse_args()
    try:
        url = os.environ["DATABASE_URL"]
        if url.startswith(("postgres://", "postgresql://")):
            url = "postgresql+psycopg://" + url.split("://", 1)[1]
        if not url.startswith(("postgresql+psycopg://", "postgresql+psycopg2://")):
            raise ValueError("PostgreSQL required")
        if args.mode == "apply" and os.getenv("SECRET_KEY", "") in ("", "dev-secret-key-change-me"):
            raise ValueError("Set SECRET_KEY before switching private media")
        migrate(sa.create_engine(url, hide_parameters=True),
                os.environ["SUPABASE_URL"].strip().rstrip("/"), args.mode)
    except Exception as exc:
        sys.exit(f"Migration stopped ({type(exc).__name__}). Check configuration, source files and access.")
