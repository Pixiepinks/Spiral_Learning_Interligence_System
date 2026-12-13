"""Admin review of a single image at a time. Never send source URLs to the browser."""
import base64
import io
import os
import secrets

from flask import Blueprint, current_app, redirect, render_template, request, session, url_for
from itsdangerous import URLSafeTimedSerializer
from PIL import Image

import lesson_inventory as inv
import reviewed_media as workflow

review = Blueprint("lesson_review", __name__, url_prefix="/admin/lesson-media")


@review.after_request
def protect(response):
    response.headers.update({
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; img-src data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
    })
    return response


@review.route("/<batch>", defaults={"index": 0}, methods=["GET", "POST"])
@review.route("/<batch>/<int:index>", methods=["GET", "POST"])
def inspect_image(batch, index):
    if (session.get("admin_logged_in") is not True or
            len(current_app.secret_key or "") < 32 or
            len(os.getenv("ADMIN_PASSWORD", "")) < 12 or
            not os.getenv("MEDIA_REVIEW_KEY")):
        return "", 403
    try:
        engine = current_app.extensions["sqlalchemy"].engine
        items = workflow.batch_items(batch)
        if index == len(items):
            return "End of review. Run the console plan to check approvals."
        item = items[index]
        following = url_for(".inspect_image", batch=batch, index=index + 1)
        key = workflow.decision_key(batch, index)
        if workflow.manifest(key, optional=True) is not None:
            return redirect(following, 303)
        signer = URLSafeTimedSerializer(os.environ["MEDIA_REVIEW_KEY"], salt="review-form-v1")
        binding = [session.setdefault("review_nonce", secrets.token_hex(24)), batch, index,
                   inv.digest(workflow.canonical(item))]
        if request.method == "POST":
            if signer.loads(request.form["token"], max_age=900) != binding:
                return "", 403
            action = request.form["decision"]
            if action == "reject":
                workflow.manifest(key, {"reject": item})
                return redirect(following, 303)
            if action != "approve" or request.form.get("confirmed") != "yes":
                return "", 400
        workflow.check_refs(item, inv.read_snapshot(engine)[0])
        data = workflow.checked_bytes(item)
        if request.method == "POST":
            workflow.manifest(key, {"approve": item})
            return redirect(following, 303)
        # Show a decoded, metadata-free rendering. Never embed an original file or signed link.
        preview = io.BytesIO()
        with Image.open(io.BytesIO(data)) as image:
            clean = image.convert("RGBA")
            clean.info.clear()
            clean.save(preview, "PNG")
        return render_template("lesson_review.html", token=signer.dumps(binding),
                               image=base64.b64encode(preview.getvalue()).decode(),
                               index=index + 1, total=len(items), refs=item["refs"],
                               meta=item["metadata"], following=following)
    except Exception:
        return "Review unavailable or stale. Refresh or run a new inventory.", 409
