import ast
import base64
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import secrets
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError
from flask import Flask, redirect, request, session
from PIL import Image
import sqlalchemy as sa

import lesson_inventory as inv
from lesson_review import review
import media_storage as media
import reviewed_media as flow

ROOT = Path(__file__).resolve().parents[1]


def png(color):
    data = io.BytesIO()
    Image.new("RGB", (5, 4), color).save(data, "PNG")
    return data.getvalue()


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, dict(
            SUPABASE_URL="https://example.invalid", MEDIA_REVIEW_KEY=secrets.token_hex(32),
            ADMIN_PASSWORD=secrets.token_hex(16), AWS_S3_BUCKET_NAME="test")))
        self.enterContext(patch.object(inv, "FIELDS", {
            "lesson_slide": "image_url activity_json", "student": "profile_image_url",
            "subscription_payments": "proof_url"}))
        self.files = {}
        self.enterContext(patch.object(media, "storage", return_value=(self, "test")))
        self.source = inv.prefix() + "lesson-9/slide-temp/" + "1"*20 + "-abcdef0123-example.png"
        self.original = json.dumps({"type": "quiz", "items": [
            {"image_url": self.source, "score": 5}, {"image_bw": self.source},
            {"image_url": "/static/existing.png"}], "label": "පාඩම"}, indent=2, ensure_ascii=False)
        self.download = self.enterContext(patch.object(inv, "download", return_value=png("green")))
        self.engine = sa.create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("create table student(id integer, profile_image_url text, avatar_url text)")
            conn.exec_driver_sql("create table subscription_payments(id integer, proof_url text)")
            conn.exec_driver_sql("create table lesson_slide(id integer, lesson_id integer, image_url text, activity_json text)")
            conn.exec_driver_sql("insert into lesson_slide values(4,9,?,?)", (self.source, self.original))
        self.app = Flask("testing", template_folder=str(ROOT / "templates"))
        self.app.secret_key = secrets.token_hex(32)
        self.app.register_blueprint(review)
        self.app.extensions["sqlalchemy"] = SimpleNamespace(engine=self.engine)
        self.client = self.app.test_client()
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def put_object(self, Bucket, Key, Body, IfNoneMatch=None, **kwargs):
        if not re.fullmatch(r"lesson-images/[a-f0-9]{64}\.png", Key):
            self.assertEqual(IfNoneMatch, "*")
        self.assertNotIn(Key, self.files)
        self.files[Key] = Body

    def get_object(self, Bucket, Key):
        if Key not in self.files:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": io.BytesIO(self.files[Key])}

    def sql(self, statement, params=()):
        with self.engine.begin() as conn:
            conn.exec_driver_sql(statement, params)

    def start(self):
        items = inv.inventory(self.engine)
        self.assertEqual(len(items), 1)
        self.assertEqual(self.files, {})
        self.assertNotIn("example.png", self.output.getvalue())
        self.batch = flow.new_review(items)
        self.url = "/admin/lesson-media/" + self.batch
        self.item = items[0]

    def approve(self):
        self.start()
        self.assertEqual(self.client.get(self.url).status_code, 403)
        with self.client.session_transaction() as state:
            state["admin_logged_in"] = True
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertIn("no-store", page.headers["Cache-Control"])
        self.assertNotIn(self.source.encode(), page.data)
        embedded = re.search(rb'data:image/([a-z]+);base64,([^"]+)', page.data)
        self.assertEqual(embedded[1].decode(), self.item["metadata"]["format"].lower())
        self.preview = base64.b64decode(embedded[2], validate=True)
        token = re.search(rb'name="token" value="([^"]+)"', page.data)[1].decode()
        form = dict(token=token, confirmed="yes", decision="approve")
        self.assertEqual(self.client.post(self.url, data={**form, "token": "bad"}).status_code, 409)
        self.assertEqual(self.client.post(self.url, data=form).status_code, 303)
        self.plan = inv.digest(flow.canonical([self.batch, [self.item]]))

    def test_copy_apply_verify_rollback(self):
        self.approve()
        for mode in ("plan", "copy", "copy", "apply"):
            items = flow.prepare(self.engine, self.batch, mode, self.plan)
        flow.apply(self.engine, items, self.plan)
        flow.restore_or_verify(self.engine, self.plan, False)
        _, values = inv.read_snapshot(self.engine)
        path = media.PREFIX + self.item["destination"]
        self.assertEqual(values[4, "activity_json"], self.original.replace(self.source, path))
        self.assertEqual(values[4, "image_url"], path)
        self.assertTrue(all(self.source.encode() not in data for data in self.files.values()))
        flow.restore_or_verify(self.engine, self.plan, True)
        self.assertEqual(inv.read_snapshot(self.engine)[1][4, "activity_json"], self.original)

    def test_private_references_and_profile_names(self):
        self.sql("insert into student values(1,?,?)", (self.source, self.source.replace("/", "%2F")))
        self.sql("insert into subscription_payments values(1,?)", (self.source + "?token=hidden",))
        self.sql("insert into lesson_slide values(5,9,?,null)", (inv.prefix() + "students/1/private.png",))
        self.assertEqual(inv.inventory(self.engine), [])
        self.download.assert_not_called()
        self.assertIn("private-or-other-reference", self.output.getvalue())
        self.assertIn("unknown-or-private-provenance", self.output.getvalue())

    def test_unapproved_expired_and_tampered(self):
        self.start()
        with self.assertRaises(ValueError):
            flow.approved(self.engine, self.batch)
        with patch.object(flow.time, "time", return_value=9999999999):
            with self.assertRaises(ValueError):
                flow.batch_items(self.batch)
        self.files[next(iter(self.files))] = b"tampered"
        from cryptography.fernet import InvalidToken
        with self.assertRaises(InvalidToken):
            flow.batch_items(self.batch)

    def test_changed_source_and_new_private_alias(self):
        self.approve()
        self.download.return_value = png("red")
        with self.assertRaises(ValueError):
            flow.prepare(self.engine, self.batch, "copy", self.plan)
        self.assertNotIn(self.item["destination"], self.files)
        self.sql("insert into student values(1,null,?)", (self.source.replace("/", "%2F"),))
        with self.assertRaises(ValueError):
            flow.approved(self.engine, self.batch)

    def test_corrupt_copy_and_concurrent_edit(self):
        self.approve()
        self.files[self.item["destination"]] = b"bad"
        with self.assertRaises(ValueError):
            flow.prepare(self.engine, self.batch, "copy", self.plan)
        self.assertEqual(self.files[self.item["destination"]], b"bad")
        self.sql("update lesson_slide set activity_json=activity_json || ' '")
        with self.assertRaises(ValueError):
            flow.approved(self.engine, self.batch)

    def test_transaction_failure_rolls_back_earlier_field(self):
        with self.assertRaises(ValueError), self.engine.begin() as conn:
            flow.update(conn, [[4, "image_url", self.source, "test"],
                               [4, "activity_json", "stale", "changed"]])
        self.assertEqual(inv.read_snapshot(self.engine)[1][4, "image_url"], self.source)

    def test_private_access_and_new_upload(self):
        # Load the real handlers without executing app.py's startup migrations.
        tree = ast.parse((ROOT / "app.py").read_text())
        tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in {"serve_media", "upload_profile_image_to_supabase"}]
        student = Mock()
        payment = Mock()
        scope = dict(app=self.app, Student=student, SubscriptionPayment=payment, media=media,
                     os=os, request=request, session=session, redirect=redirect)
        from datetime import datetime
        from werkzeug.utils import secure_filename
        scope.update(datetime=datetime, secure_filename=secure_filename)
        exec(compile(tree, "handlers", "exec"), scope)
        with patch.object(media, "upload", return_value=("path", None)) as upload:
            scope["upload_profile_image_to_supabase"](3, png("red"), "image/png")
            self.assertEqual(upload.call_args.args[0], "student-profile-images")
        with patch.object(media, "signed_url", return_value="/test") as sign:
            for folder, model in [("student-profile-images", student), ("payment-proofs", payment)]:
                path = "/media/" + folder + "/" + "a"*32 + ".png"
                with self.client.session_transaction() as state:
                    state.clear()
                self.assertEqual(self.client.get(path).status_code, 403)
                with self.client.session_transaction() as state:
                    state["student_id"] = 3
                query = model.query.filter_by.return_value
                query.first.return_value = None
                self.assertEqual(self.client.get(path).status_code, 403)
                query.first.return_value = object()
                self.assertEqual(self.client.get(path).status_code, 302)
            self.assertEqual(sign.call_count, 2)

    def test_audit_redaction_and_unknown_json_field(self):
        self.sql("update lesson_slide set activity_json=?", (json.dumps({"notes": self.source}),))
        for i, url in enumerate(["https://hidden.invalid/private", "data:image/png;base64,hidden",
                                 "/static/hidden.png"]):
            self.sql("insert into lesson_slide values(?,9,?,null)", (10+i, url))
        self.assertFalse(inv.inventory(self.engine))
        self.download.assert_not_called()
        report = self.output.getvalue()
        self.assertNotIn("hidden", report)
        for kind in ("inline", "external", "local"):
            self.assertIn('"audit": "' + kind + '"', report)

    def test_spoofed_manifest_and_wrong_plan(self):
        self.approve()
        with self.assertRaises(ValueError):
            flow.prepare(self.engine, self.batch, "copy", "0"*64)
        self.assertNotIn(self.item["destination"], self.files)
        keys = sorted(self.files)
        self.files[keys[0]] = self.files[keys[1]]
        with self.assertRaises(ValueError):
            flow.approved(self.engine, self.batch)

    def test_private_link_added_after_backup(self):
        self.approve()
        flow.prepare(self.engine, self.batch, "copy", self.plan)
        real_manifest = flow.manifest

        def late_edit(key, value=None, optional=False):
            result = real_manifest(key, value, optional)
            if value is not None:
                self.sql("insert into subscription_payments values(1,?)", (self.source,))
            return result

        with patch.object(flow, "manifest", side_effect=late_edit), self.assertRaises(ValueError):
            flow.apply(self.engine, [self.item], self.plan)
        self.assertEqual(inv.read_snapshot(self.engine)[1][4, "activity_json"], self.original)

    def test_mixed_approvals_preserve_unreviewed_image(self):
        other = inv.prefix() + "grade-1/module-2/chapter-3/select-color/4/balloon-bw.png"
        mixed = json.dumps({"items": [{"image_url": self.source}, {"image_bw": other}]})
        self.sql("update lesson_slide set activity_json=?", (mixed,))
        candidates = inv.inventory(self.engine)
        self.assertEqual(len(candidates), 2)
        batch = flow.new_review(candidates)
        flow.manifest(flow.decision_key(batch, 0), {"reject": candidates[0]})
        flow.manifest(flow.decision_key(batch, 1), {"approve": candidates[1]})
        items, count = flow.approved(self.engine, batch)
        self.assertEqual((len(items), count), (1, 2))
        changes = flow.build_changes(items, *inv.read_snapshot(self.engine))
        self.assertEqual(changes[0][3], mixed.replace(self.source, "/media/" + items[0]["destination"]))

    def test_exact_sanitized_preview_is_copied_and_bound_to_source(self):
        stream = io.BytesIO()
        Image.new("RGBA", (6, 2), (50, 10, 90, 30)).save(
            stream, "WEBP", lossless=True, xmp=b"private-source-tag")
        source = stream.getvalue()
        self.download.return_value = source
        self.approve()
        meta = self.item["metadata"]
        self.assertTrue(self.item["destination"].endswith(".webp"))
        self.assertEqual(meta["source_sha256"], inv.digest(source))
        self.assertEqual(meta["destination_sha256"], inv.digest(self.preview))
        self.assertNotEqual(source, self.preview)
        self.assertNotIn(b"private-source-tag", self.preview)
        self.assertNotIn("private-source-tag", self.output.getvalue())
        summary = json.loads(self.output.getvalue().splitlines()[-1])
        self.assertEqual(summary["adjustment_counts"], {"extension-mismatch": 1, "metadata-xmp": 1})
        self.assertEqual(summary["failure_counts"], {})
        # A metadata-only edit still invalidates the source binding.
        self.download.return_value = self.preview
        with self.assertRaises(ValueError):
            flow.prepare(self.engine, self.batch, "copy", self.plan)
        self.download.return_value = source
        items = flow.prepare(self.engine, self.batch, "copy", self.plan)
        self.assertEqual(self.files[self.item["destination"]], self.preview)
        self.files[self.item["destination"]] = source
        with self.assertRaises(ValueError):
            flow.prepare(self.engine, self.batch, "apply", self.plan)
        self.files[self.item["destination"]] = self.preview
        flow.apply(self.engine, items, self.plan)
        backup = flow.manifest("rollback-" + self.plan)
        self.assertEqual(backup["items"][0]["metadata"], meta)
        flow.restore_or_verify(self.engine, self.plan, True)
        self.assertEqual(inv.read_snapshot(self.engine)[1][4, "image_url"], self.source)

    def test_inventory_reason_counts_and_redaction(self):
        for n in range(2):
            path = self.source.replace("-example", "-sensitive" + str(n))
            self.sql("insert into lesson_slide values(?,9,?,null)", (10+n, path))
        for n in range(9):
            url = "/static/sensitive.png" if n < 7 else "https://sensitive.invalid/secret"
            self.sql("insert into lesson_slide values(?,9,?,null)", (20+n, url))
        self.sql("update lesson_slide set activity_json=null")
        self.download.side_effect = [inv.SourceError("http-404"), inv.SourceError("http-404"),
                                     RuntimeError("sensitive.invalid/secret")]
        with patch.object(media, "storage") as storage:
            self.assertEqual(inv.inventory(self.engine), [])
            storage.assert_not_called()
        raw = self.output.getvalue()
        for text in ("sensitive", "secret", "example.png", "https://"):
            self.assertNotIn(text, raw)
        summary = json.loads(raw.splitlines()[-1])
        self.assertEqual(summary["audit_counts"], {"local": 7, "external": 2})
        self.assertEqual(summary["failure_counts"], {"http-404": 2, "unexpected-validation-error": 1})
        self.assertEqual(summary["unresolved"], 3)

    def test_old_review_does_not_authorize_new_pipeline(self):
        batch = "1" * 32
        flow.manifest(batch + "/inventory", dict(expires=9999999999, items=[{}]))
        with self.assertRaises(ValueError):
            flow.batch_items(batch)

    def test_changed_encoder_output_is_rejected(self):
        self.approve()
        changed = dict(self.item["metadata"], destination_sha256=inv.digest(b"other"))
        with patch.object(flow, "sanitize", return_value=(b"other", changed)), self.assertRaises(ValueError):
            flow.prepare(self.engine, self.batch, "copy", self.plan)
        self.assertNotIn(self.item["destination"], self.files)

    def sequential_migrations(self):
        import final_media as final
        origin = "https://example.supabase.co"
        self.enterContext(patch.dict(os.environ, SUPABASE_URL=origin, SUPABASE_BUCKET=inv.BUCKET))
        self.source = self.source.replace("https://example.invalid", origin)
        self.original = self.original.replace("https://example.invalid", origin).replace(
            "/static/existing.png", origin + "/storage/v1/object/public/lesson-images/hidden.png")
        self.sql("update lesson_slide set image_url=?,activity_json=?", (self.source, self.original))
        self.approve()
        items = flow.prepare(self.engine, self.batch, "copy", self.plan)
        flow.apply(self.engine, items, self.plan)
        flow.restore_or_verify(self.engine, self.plan, False)
        self.enterContext(patch.object(final.general, "FIELDS", inv.FIELDS))
        self.fetch = self.enterContext(patch.object(final.general, "download", return_value=png("purple")))
        final.general.migrate(self.engine, origin, "apply")
        self.fetch.reset_mock()
        with self.assertRaises(ValueError):
            flow.restore_or_verify(self.engine, self.plan, False)
        self.key = self.item["destination"]
        self.general_key = next(k for k in self.files if k.startswith("lesson-images/") and k != self.key)

    def final_check(self, compare=True):
        import final_media
        files = self.files.copy()
        with patch.object(flow, "create", side_effect=AssertionError), patch.object(media, "put", side_effect=AssertionError):
            result = final_media.audit(self.engine, self.plan, compare, (1, 3, 1, 1), ())
        self.assertEqual(files, self.files)
        self.assertNotIn("hidden", json.dumps(result))
        self.assertNotIn("https://", json.dumps(result))
        return result

    def test_final_sequential_general_substitution(self):
        self.sequential_migrations()
        self.sql("PRAGMA query_only=ON")
        report = self.final_check(False)
        self.fetch.assert_not_called()
        self.assertEqual(report["other_changes"], {"general-pattern-only": 1})
        self.assertEqual(report["status"], "investigate")
        report = self.final_check()
        self.assertEqual(report["reviewed_fields"]["whole-field-different"], 1)
        self.assertEqual(report["reviewed_references"], {"verified": 3})
        self.assertEqual(report["other_changes"], {"general-source-match": 1})
        self.assertEqual(report["general_objects"], {"verified": 1})
        self.assertEqual(report["status"], "mapped-integrity-verified")
        self.fetch.return_value = png("red")
        self.assertEqual(self.final_check()["other_changes"], {"general-source-mismatch": 1})

    def test_final_missing_corrupt_and_tampered(self):
        self.sequential_migrations()
        self.files.pop(self.key)
        self.files[self.general_key] = b"bad"
        report = self.final_check()
        self.assertEqual(report["reviewed_objects"], {"missing": 1})
        self.assertEqual(report["general_objects"], {"checksum-mismatch": 1})
        self.files[self.key] = b"bad"
        self.assertEqual(self.final_check()["reviewed_objects"], {"checksum-mismatch": 1})
        self.files["_slis_review/v1/rollback-" + self.plan] = b"bad"
        self.assertEqual(self.final_check()["manifest"], "authentication-failed")

    def test_final_unauthorized_change_and_duplicate(self):
        self.sequential_migrations()
        text = inv.read_snapshot(self.engine)[1][4, "activity_json"]
        obj = json.loads(text)
        obj["items"][0]["score"] = 100
        obj["items"][0]["image_url"] = "/media/" + self.general_key
        obj["items"].append({"image_url": "/media/" + self.key})
        self.sql("update lesson_slide set activity_json=?", (json.dumps(obj),))
        result = self.final_check()
        self.assertEqual(result["reviewed_references"]["altered"], 1)
        self.assertEqual(result["issues"]["unexpected-reviewed-reference"], 1)
        self.assertEqual(result["other_changes"]["unexpected-field-edit"], 2)
        self.assertEqual(result["status"], "investigate")
        self.sql("update lesson_slide set activity_json=?", ('{"k":1,"k":2}',))
        self.assertEqual(self.final_check()["reviewed_references"]["missing-or-invalid-field"], 2)

    def test_final_private_and_lesson_drift(self):
        self.sequential_migrations()
        self.sql("insert into student values(1,?,null)", ("/media/" + self.key,))
        self.sql("update lesson_slide set lesson_id=100")
        result = self.final_check()
        self.assertEqual(result["issues"]["privacy-category-mismatch"], 1)
        self.assertEqual(result["reviewed_references"]["lesson-changed"], 3)
        self.assertEqual(result["status"], "investigate")

    def test_final_local_and_external_audit(self):
        from final_media import remaining_status
        self.assertEqual(remaining_status("/static/images/questions/g1_q30.png"), "local-tracked-image")
        self.assertEqual(remaining_status("/static/images/questions/missing.png"), "local-missing")
        self.assertEqual(remaining_status("https://elsewhere.invalid/?secret"), "external-unverified")
        self.assertEqual(remaining_status("https://test.supabase.co/xxx"), "supabase-reference")

    def test_final_missing_manifest_and_absent_review_key(self):
        import final_media
        self.plan = "a" * 64
        result = self.final_check()
        self.assertEqual(result["manifest"], "missing")
        with patch.dict(os.environ, MEDIA_REVIEW_KEY=""):
            self.assertEqual(self.final_check()["manifest"], "review-key-configuration")
        self.assertEqual(final_media.storage_error(ClientError(
            {"Error": {"Code": "AccessDenied"}}, "GetObject")), "access-denied")

    def test_final_missing_position_and_format_only_change(self):
        self.sequential_migrations()
        obj = json.loads(inv.read_snapshot(self.engine)[1][4, "activity_json"])
        self.sql("update lesson_slide set activity_json=?", (json.dumps(obj, sort_keys=True),))
        self.assertEqual(self.final_check()["reviewed_references"]["verified"], 3)
        del obj["items"][1]["image_bw"]
        self.sql("update lesson_slide set activity_json=?", (json.dumps(obj),))
        report = self.final_check()
        self.assertEqual(report["reviewed_references"]["missing-position"], 1)
        self.assertEqual(report["status"], "investigate")

    def test_final_without_supabase_settings(self):
        self.sequential_migrations()
        with patch.dict(os.environ, SUPABASE_URL="", SUPABASE_SERVICE_ROLE_KEY="", SUPABASE_BUCKET=""):
            report = self.final_check()
        self.fetch.assert_not_called()
        self.assertEqual(report["other_changes"], {"origin-unverified": 1})
        self.assertEqual(report["reviewed_objects"], {"verified": 1})
        self.assertEqual(report["general_objects"], {"verified": 1})

    def test_reconciliation_uses_authenticated_overlap_without_writes(self):
        import final_media
        self.sequential_migrations()
        self.sql("PRAGMA query_only=ON")
        with patch.object(flow, "create", side_effect=AssertionError):
            report = final_media.audit(self.engine, self.plan, True, (1, 3, 2, 1), (), reconcile=True)
        self.assertEqual(report["reconciliation"]["recovered_source_target_pairs"], 1)
        self.assertEqual(report["reconciliation"]["reference_occurrences"], 1)
        self.assertFalse(report["reconciliation"]["complete_structural_mapping"])
        self.assertEqual(report["issues"]["general-keys-count-difference"], 1)
        self.assertEqual(report["status"], "investigate")
        self.assertNotIn("hidden.png", json.dumps(report))
