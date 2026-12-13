import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import sqlalchemy as sa

import migrate_media as migration

ORIGIN = "https://hidden.invalid"
BASE = ORIGIN + "/storage/v1/object/public/"


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.engine = sa.create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        self.fields = {"lesson_slide": "image_url activity_json", "student": "profile_image_url",
                       "subscription_payments": "proof_url"}
        self.enterContext(patch.object(migration, "FIELDS", self.fields))
        self.enterContext(patch.dict(os.environ, {"SUPABASE_BUCKET": "student-profile-images"}))
        for obj, name in [(migration, "download"), (migration.media, "storage"),
                          (migration.media, "copy_verified")]:
            mock = self.enterContext(patch.object(obj, name))
            self.addCleanup(mock.assert_not_called)
        with self.engine.begin() as conn:
            for name, columns in self.fields.items():
                defs = ", ".join(f"{col} TEXT" for col in columns.split())
                conn.exec_driver_sql(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY, {defs})")

    def scan(self, slides, profiles=(), receipts=()):
        with self.engine.begin() as conn:
            for name, rows in zip(self.fields, (slides, profiles, receipts)):
                for row in rows:
                    params = ", ".join("?" for _ in row)
                    conn.exec_driver_sql(f"INSERT INTO {name} VALUES ({params})", row)
            conn.exec_driver_sql("PRAGMA query_only=ON")
        output = io.StringIO()
        with redirect_stdout(output):
            migration.migrate(self.engine, ORIGIN, "diagnose")
        raw = output.getvalue()
        for secret in ("hidden", "sensitive", "secret", "@", "https:", "token=", ".png", ".pdf"):
            self.assertNotIn(secret, raw)
        *rows, summary = map(json.loads, raw.splitlines())
        return rows, summary["summary"]

    def test_multiple_conflicts_in_json_and_other_rows(self):
        photo = BASE + "student-profile-images/sensitive.png"
        receipt = BASE + "payment-proofs/secret.pdf"
        rows, totals = self.scan([(1, photo, json.dumps([photo, receipt])),
                                  (2, receipt, None), (3, BASE + "lesson-images/hidden.png", None)],
                                 [(1, photo)], [(1, receipt)])
        self.assertEqual(totals["conflicting_records"], 2)
        self.assertEqual(totals["plan_conflicting_records"], 2)
        self.assertEqual(totals["conflict_references"], 4)
        self.assertEqual([r["record_id"] for r in rows if r["table"] == "lesson_slide"], [1, 1, 1, 2])
        self.assertEqual(rows[1]["column"], "activity_json")
        self.assertEqual(rows[1]["destination"], "lesson-images")
        self.assertEqual(rows[2]["source"], "payment-proofs")
        with self.assertRaisesRegex(ValueError, "Private source in public field"):
            migration.migrate(self.engine, ORIGIN, "plan")

    def test_nonstandard_links_and_malformed_json_do_not_stop_scan(self):
        signed = ORIGIN + "/storage/v1/object/sign/payment-proofs/sensitive.pdf?token=secret"
        escaped = json.dumps([BASE + "student-profile-images/secret.png"]).replace("/", r"\/")
        rows, totals = self.scan([
            (1, signed, escaped),
            (2, BASE + "sensitive/hidden%20file.png", '{"sensitive@hidden":'),
            (3, BASE + "lesson-images/../secret.png", None),
            (4, "https://sensitive.invalid/storage/v1/render/image/public/lesson-images/secret.gif", None),
            (5, "data:image/png;base64,sensitive", None),
            (6, BASE + "payment-proofs/hidden.png", None)])
        reasons = {reason for row in rows for reason in row["reasons"]}
        self.assertTrue({"signed URL", "query or fragment", "unknown bucket", "encoded path",
                         "malformed JSON", "invalid object path", "unsupported storage route",
                         "unsupported destination file type", "different origin or relative URL",
                         "unsupported URL format"} <= reasons)
        self.assertEqual(totals["conflicting_records"], 2)
        self.assertEqual(totals["plan_conflicting_records"], 1)
        self.assertEqual(totals["conflict_references"], 3)
        self.assertEqual(totals["records_with_findings"], 6)

    def test_private_destination_and_missing_schema(self):
        self.fields["student"] += " missing_column"
        rows, totals = self.scan([], [(7, BASE + "lesson-images/hidden.png")],
                                 [(7, BASE + "student-profile-images/secret.png")])
        self.assertEqual(totals["missing_columns"], 1)
        self.assertEqual(totals["conflicting_records"], 0)
        self.assertEqual(totals["records_with_findings"], 2)
        self.assertEqual(rows[1]["destination"], "student-profile-images")
        self.assertIn("different private category", rows[2]["reasons"])
