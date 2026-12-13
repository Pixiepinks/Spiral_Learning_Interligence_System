"""Private Railway S3 storage. Only stable application paths belong in the database."""
import hashlib
import os
import re
import uuid
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

PUBLIC = {"subject-images", "module-images", "chapter-images", "lesson-images",
          "question-images", "lesson-audio", "payment-assets"}
PRIVATE = {"student-profile-images", "payment-proofs"}
TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
         "webp": "image/webp", "mp3": "audio/mpeg", "pdf": "application/pdf"}
PREFIX = "/media/"
ERRORS = (BotoCoreError, ClientError, ValueError, OSError)


def enabled():
    # A Railway service that loses its bucket references must fail closed.
    return any(os.getenv(name) for name in (
        "RAILWAY_SERVICE_ID", "RAILWAY_ENVIRONMENT_ID", "AWS_S3_BUCKET_NAME", "AWS_ENDPOINT_URL"
    ))


@lru_cache(maxsize=1)
def storage():
    names = ("AWS_ENDPOINT_URL", "AWS_S3_BUCKET_NAME", "AWS_DEFAULT_REGION",
             "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")
    if not all(os.getenv(name, "").strip() for name in names):
        raise ValueError("Incomplete Railway storage configuration")
    endpoint, bucket, region, access, secret = (os.environ[n].strip() for n in names)
    if not endpoint.startswith("https://"):
        raise ValueError("HTTPS required")
    client = boto3.client(
        "s3", endpoint_url=endpoint, region_name=region,
        aws_access_key_id=access, aws_secret_access_key=secret,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      request_checksum_calculation="when_required",
                      connect_timeout=4, read_timeout=12, retries={"total_max_attempts": 2}),
    )
    return client, bucket


def valid_key(key):
    folder, _, name = key.partition("/")
    if folder not in PUBLIC | PRIVATE or not re.fullmatch(r"(?:[a-f0-9]{32}|[a-f0-9]{64})\.[a-z0-9]+", name):
        return False
    ext = name.split(".")[-1]
    if folder == "lesson-audio":
        return ext == "mp3"
    return ext in {"png", "jpeg", "jpg", "webp"} or (folder == "payment-proofs" and ext == "pdf")


def put(key, data):
    if not data or not valid_key(key):
        raise ValueError("Invalid media")
    client, bucket = storage()
    client.put_object(Bucket=bucket, Key=key, Body=data,
                      ContentType=TYPES[key.rsplit(".", 1)[1]])


def upload(folder, filename, data):
    if folder in PRIVATE and os.getenv("SECRET_KEY", "").strip() in ("", "dev-secret-key-change-me"):
        return None, "Configure a secure application SECRET_KEY before uploading private files."
    ext = filename.rsplit(".", 1)[-1].lower()
    key = f"{folder}/{uuid.uuid4().hex}.{ext}"
    try:
        put(key, data)
    except ERRORS:
        return None, "Media upload failed. Check Railway bucket configuration and retry."
    return PREFIX + key, None


def signed_url(key):
    if not valid_key(key):
        raise ValueError("Invalid key")
    client, bucket = storage()
    return client.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": key},
                                         ExpiresIn=120)


def copy_verified(folder, filename, data):
    """Content-addressed keys let an interrupted run resume without overwriting files."""
    ext = filename.rsplit(".", 1)[-1].lower()
    digest = hashlib.sha256(data).hexdigest()
    key = f"{folder}/{digest}.{ext}"
    if not data or not valid_key(key):
        raise ValueError("Invalid media")
    client, bucket = storage()
    params = {"Bucket": bucket, "Key": key}
    try:
        result = client.get_object(**params)
    except ClientError as error:
        if error.response["Error"]["Code"] != "NoSuchKey":
            raise
        put(key, data)
        result = client.get_object(**params)
    with result["Body"] as body:
        if body.read(len(data) + 1) != data:
            raise ValueError("Copy verification failed")
    return PREFIX + key
