"""Read-only reconciliation helpers. Never log keys, source URLs or private IDs."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlsplit

import requests

import media_storage as media
from migrate_media import PRIVATE_FIELDS


def historical_target(field, value):
    origin = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    if not origin:
        return None
    match = re.fullmatch(re.escape(origin) + r"/storage/v1/object/public/([\w-]+)/([\w./-]+)", value)
    if not match or any(p in {"", ".", ".."} for p in match[2].split("/")):
        return None
    folder = match[1]
    if folder == os.getenv("SUPABASE_BUCKET", "").strip() and folder not in media.PRIVATE:
        folder = "lesson-images"
    target = PRIVATE_FIELDS.get(field, folder)
    if folder not in media.PUBLIC | media.PRIVATE or (target in media.PRIVATE and field not in PRIVATE_FIELDS):
        return None
    return target


def reconcile(values, expected, historical, slots, baseline):
    """Join by exact JSON position. Never infer distinct source URLs from reuse."""
    occurrences = defaultdict(list)
    destinations = {}
    fields = set()
    counts = Counter()
    other_references = Counter()
    for loc, text in values.items():
        try:
            current = slots(loc[2], text)
        except (ValueError, TypeError, RecursionError):
            counts["invalid_fields"] += 1
            continue
        for path, value in current.items():
            if not isinstance(value, str) or not value:
                continue
            if media.PREFIX not in value:
                if not loc[2].endswith("_json"):
                    if value.startswith(("http://", "https://", "//")):
                        other_references["external"] += 1
                    elif value.startswith(("/static/", "static/", "/assets/", "assets/")):
                        other_references["local"] += 1
                    elif value.startswith("data:"):
                        other_references["inline"] += 1
                    else:
                        counts["unrecognized_media_references"] += 1
                continue
            key = value.removeprefix(media.PREFIX)
            if not value.startswith(media.PREFIX) or not media.valid_key(key):
                counts["unrecognized_media_references"] += 1
                continue
            folder, filename = key.split("/")
            if PRIVATE_FIELDS.get(loc[2]) != (folder if folder in media.PRIVATE else None):
                counts["privacy_mismatches"] += 1
                continue
            if len(filename.split(".")[0]) != 64:
                continue
            occurrences[key].append(loc)
            destinations[loc, path] = key
            fields.add(loc)

    # The authenticated reviewed after-images predate the general migration.
    history = {("lesson_slide", sid, col): text for (sid, col), text in expected.items()}
    if historical is not None:
        for loc, text in history.items():
            if historical.get(loc) != text:
                counts["historical_snapshot_disagreements"] += 1
        history.update(historical)
    pairs = defaultdict(set)
    by_key = defaultdict(set)
    matched = set()
    for loc, text in history.items():
        try:
            previous = slots(loc[2], text)
        except (ValueError, TypeError, RecursionError):
            counts["historical_invalid_fields"] += 1
            continue
        for path, source in previous.items():
            if not isinstance(source, str) or "/storage/v1/" not in source:
                continue
            target = historical_target(loc[2], source)
            if not target:
                counts["historical_unrecognized"] += 1
                continue
            pair = (source, target)
            key = destinations.get((loc, path))
            pairs.setdefault(pair, set())
            if (not key or key.split("/")[0] != target
                    or key.rsplit(".", 1)[1] != source.rsplit(".", 1)[-1].lower()):
                counts["historical_position_mismatch"] += 1
                continue
            pairs[pair].add(key)
            by_key[key].add(pair)
            matched.add((loc, path))
    groups = []
    for key, locations in sorted(occurrences.items()):
        if len(locations) > 1:
            groups.append(dict(group=len(groups)+1, category=key.split("/")[0],
                               occurrences=len(locations), fields=len(set(locations)),
                               distinct_recovered_pairs=len(by_key[key])))
    counts["inconsistent_pairs"] = sum(len(keys) > 1 for keys in pairs.values())
    complete = (historical is not None and not any(counts.values())
                and len(pairs) == baseline[2] and len(fields) == baseline[3]
                and matched == destinations.keys() and all(len(keys) == 1 for keys in pairs.values()))
    return dict(
        reported_source_target_pairs=baseline[2], recovered_source_target_pairs=len(pairs),
        historical_source="isolated-snapshot-and-reviewed" if historical is not None else "reviewed-fields-only",
        complete_structural_mapping=complete, original_general_hash_manifest=False,
        unique_keys=len(occurrences), reference_occurrences=len(destinations), unique_fields=len(fields),
        shared_keys=len(groups), groups=groups, other_direct_references=other_references, unmatched_occurrences=len(destinations)-len(matched),
        excess_occurrences=len(destinations)-len(occurrences),
        distinct_pair_collapses=sum(max(0, len(group)-1) for group in by_key.values()),
        reported_pair_gap=baseline[2]-len(occurrences),
        explanation="structural-mapping-only" if complete else "historical-evidence-incomplete",
        diagnostics=counts)


def question_path(value, root):
    """Only reveal tracked paths and app-generated numeric question names."""
    if not value:
        return {"state": "no-reference"}
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return {"state": "invalid"}
    if parsed.scheme or parsed.netloc:
        return {"state": "not-local"}
    path = unquote(parsed.path).lstrip("/")
    if "\\" in path or any(part in {"", ".", ".."} for part in path.split("/")):
        return {"state": "invalid-path"}
    baseline = json.loads((root / "docs/media-baseline.json").read_text())
    known = [p for p in baseline if p.casefold() == path.casefold()]
    name = Path(path).name
    matches = [p for p in baseline if Path(p).name.casefold() == name.casefold()]
    result = dict(path_fingerprint=sha256(path.encode()).hexdigest(),
                  question_directory=path.startswith("static/images/questions/"),
                  case_match=known, tracked_basename_matches=matches)
    if known or re.fullmatch(r"static/images/questions/(?:question_\d{9,11}_\d{6}|g\d+_q\d+)\.(?:png|webp|jpe?g)", path, re.I):
        result["expected_path"] = "/" + path
    if not path.startswith(("static/", "assets/")):
        result["state"] = "check-route"
        return result
    file = root / path if path.startswith("static/") else root / "build/web" / path
    if not file.resolve().is_relative_to(root) or not file.is_file():
        result["state"] = "case-mismatch" if known and path not in known else "absent-at-path"
    else:
        result["state"] = "present"
    return result


def external(value, probe=False):
    """Optional checks reconstruct only canonical YouTube provider URLs."""
    report = dict(provider="unknown", availability="unchecked", persistence="third-party-unconfirmed")
    try:
        url = urlsplit((value or "").strip())
        host = url.hostname or ""
        if not host or url.scheme != "https" or url.netloc != host:
            return dict(report, provider="unrecognized-or-noncanonical")
        if (host.endswith((".supabase.co", ".supabase.in", ".supabase.com"))
                or "/storage/v1/" in unquote(value).lower()):
            return dict(report, provider="supabase-indicator")
        match = re.fullmatch(r"/vi/([A-Za-z0-9_-]{11})/(default|hqdefault|mqdefault|maxresdefault|sddefault|[0-3])\.jpg", url.path)
        if host in {"i.ytimg.com", "img.youtube.com"} and match and not url.query:
            target = f"https://{host}/vi/{match[1]}/{match[2]}.jpg"
            report.update(provider="youtube", kind="thumbnail")
        elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}:
            vid = url.path[1:] if host == "youtu.be" else ""
            if host != "youtu.be" and url.path == "/watch":
                vid = parse_qs(url.query, max_num_fields=30).get("v", [""])[0]
            elif host != "youtu.be" and url.path.startswith(("/embed/", "/shorts/")):
                vid = url.path.split("/")[-1]
            if not re.fullmatch("[A-Za-z0-9_-]{11}", vid):
                return dict(report, provider="youtube-unrecognized")
            target = "https://www.youtube.com/oembed?format=json&url=https://www.youtube.com/watch?v=" + vid
            report.update(provider="youtube", kind="video-metadata")
        else:
            suffix = Path(url.path).suffix.lower()
            kind = "image" if suffix in {".png", ".jpg", ".jpeg", ".webp"} else "unknown"
            return dict(report, kind=kind)
        if probe:
            with requests.head(target, timeout=(4, 8), allow_redirects=False, auth=lambda req: req) as response:
                mime = response.headers.get("Content-Type", "").lower()
                expected = "image/" if report["kind"] == "thumbnail" else "application/json"
                report["availability"] = ("headers-ok" if response.status_code == 200 and mime.startswith(expected)
                                          else "redirect" if 300 <= response.status_code < 400 else "unconfirmed")
    except (ValueError, requests.RequestException):
        report["availability"] = "unconfirmed"
    return report
