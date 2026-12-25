"""Signed SLIS communication client for the PixiePinks group gateway."""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid

import requests
from flask import session, request
from home_visits import secure_config, signature

OUTBOUND_URL = "https://pixiepinksledger-production.up.railway.app/internal/group-whatsapp/slis/send"
MAX_BODY = 32768


def enabled():
    return os.getenv("GROUP_WHATSAPP_GATEWAY_ENABLED", "").strip().lower() in {"true","1","yes","on"}


def normalized(number):
    if not isinstance(number,str):return None
    number=number.strip().removeprefix("+")
    if re.fullmatch(r"07\d{8}",number):number="94"+number[1:]
    return number if re.fullmatch(r"[1-9]\d{7,14}",number) else None


def live_enabled():
    return os.getenv("GROUP_SLIS_LIVE_ENABLED", "").strip().lower() in {"true","1","yes","on"}


def pilot_numbers():
    return {normalized(x) for x in os.getenv("GROUP_SLIS_PILOT_RECIPIENTS","").split(",") if x.strip()}


def pilot_allowed(number):
    return normalized(number) is not None and normalized(number) in pilot_numbers()


def uses_gateway(number):
    return enabled() and normalized(number) is not None and (live_enabled() or pilot_allowed(number))


def configured():
    pilots = pilot_numbers()
    return (len(os.getenv("GROUP_SLIS_GATEWAY_SECRET","")) >= 32
            and None not in pilots and (live_enabled() or bool(pilots)))


def signed_headers(direction, body, timestamp=None):
    ts=str(int(time.time()) if timestamp is None else timestamp)
    value=direction.encode()+b":"+ts.encode()+b":"+body
    sig=hmac.new(os.getenv("GROUP_SLIS_GATEWAY_SECRET","").encode(),value,hashlib.sha256).hexdigest()
    return {"Content-Type":"application/json","X-Group-Timestamp":ts,"X-Group-Signature":sig}


def verified(direction, body, headers):
    if not enabled() or not configured() or len(body)>MAX_BODY:return False
    ts=headers.get("X-Group-Timestamp","")
    if not re.fullmatch(r"\d{1,12}",ts) or abs(time.time()-int(ts))>300:return False
    return hmac.compare_digest(headers.get("X-Group-Signature",""),signed_headers(direction,body,int(ts))["X-Group-Signature"])


def private_admin():
    return (secure_config() and session.get("admin_logged_in") is True
            and hmac.compare_digest(session.get("home_visit_admin",""),
                signature("home-visit-admin:"+os.environ["ADMIN_EMAIL"]+":"+os.environ["ADMIN_PASSWORD"])))


def inbox_csrf_token():
    if "group_whatsapp_csrf" not in session:
        session["group_whatsapp_csrf"] = secrets.token_urlsafe(32)
    return session["group_whatsapp_csrf"]


def inbox_post_allowed():
    if not enabled():
        return True
    stored = session.get("group_whatsapp_csrf", "")
    submitted = request.form.get("group_whatsapp_csrf", "")
    return bool(private_admin() and stored and submitted.isascii() and hmac.compare_digest(stored, submitted))


def send(number, kind, *, post=requests.post, **kwargs):
    """No direct Meta fallback on uncertain or rejected gateway transport."""
    recipient=normalized(number)
    if not configured() or not recipient or not uses_gateway(recipient):
        return False
    if kind == "template" and not pilot_allowed(recipient):
        return False
    data={"request_id":str(uuid.uuid4()),"recipient":recipient,"type":kind,**kwargs}
    raw=json.dumps(data,separators=(",",":"),ensure_ascii=False).encode()
    if len(raw)>MAX_BODY:return False
    try:
        response=post(OUTBOUND_URL,data=raw,headers=signed_headers("outbound",raw),timeout=15,allow_redirects=False)
        return response.status_code==200 and response.json().get("accepted") is True
    except (requests.RequestException,ValueError,AttributeError):
        return False


def filter_legacy_payload(payload):
    """During pilot, old number continues for non-pilot users; no double handling."""
    if not enabled():return payload
    # Do not copy or log unrelated data into group transport.
    entries=[]
    for entry in payload.get("entry",[]) or []:
        if not isinstance(entry,dict):continue
        changes=[]
        for change in entry.get("changes",[]) or []:
            if not isinstance(change,dict):continue
            value=change.get("value")
            if not isinstance(value,dict):continue
            messages=[m for m in (value.get("messages") or []) if isinstance(m,dict) and not uses_gateway(m.get("from"))]
            if messages:
                changes.append({**change,"value":{**value,"messages":messages}})
        if changes:entries.append({**entry,"changes":changes})
    return {**payload,"entry":entries}


def validate_relay(payload):
    """Accept exactly one minimized text message from the authenticated gateway."""
    try:
        entries=payload["entry"];changes=entries[0]["changes"];value=changes[0]["value"];messages=value["messages"];m=messages[0]
        if len(entries)!=1 or len(changes)!=1 or len(messages)!=1:return False
        return (m.get("type")=="text" and isinstance(m.get("id"),str) and 0<len(m["id"])<=120
                and isinstance(m.get("text"),dict) and isinstance(m["text"].get("body"),str)
                and len(m["text"]["body"])<=4096 and normalized(m.get("from"))==m.get("from")
                and uses_gateway(m.get("from")) and isinstance(value.get("metadata"),dict)
                and isinstance(value["metadata"].get("phone_number_id"),str))
    except (KeyError,IndexError,TypeError,AttributeError):return False
