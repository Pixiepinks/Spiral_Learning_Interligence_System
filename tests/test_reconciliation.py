import json
import os
import unittest
from unittest.mock import patch

import sqlalchemy as sa

import final_media as final
import media_reconciliation as audit
import media_storage as media
import migrate_media as migration


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.origin = "https://example.supabase.co"
        self.enterContext(patch.dict(os.environ, SUPABASE_URL=self.origin, SUPABASE_BUCKET=""))
        self.base = self.origin + "/storage/v1/object/public/lesson-images/"
        self.loc = ("lesson_slide", 4, "activity_json")

    def test_deduplication_by_bytes_extension_and_category(self):
        engine = sa.create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        original = json.dumps([self.base + name for name in ("a.png", "b.png", "a.png", "c.webp")])
        with engine.begin() as conn:
            conn.exec_driver_sql("create table lesson_slide(id integer, lesson_id integer, activity_json text)")
            conn.exec_driver_sql("create table student(id integer, profile_image_url text)")
            conn.exec_driver_sql("insert into lesson_slide values (4, 1, ?)", (original,))
            conn.exec_driver_sql("insert into student values (2, ?)", (self.base + "a.png",))
        files = {}
        from botocore.exceptions import ClientError

        class Bucket:
            def get_object(self, Bucket, Key):
                from io import BytesIO
                if Key not in files:
                    raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
                return {"Body": BytesIO(files[Key])}

            def put_object(self, Bucket, Key, Body, ContentType):
                files[Key] = Body

        fields = {"lesson_slide": "activity_json", "student": "profile_image_url"}
        with patch.object(migration, "FIELDS", fields), patch.object(media, "storage", return_value=(Bucket(), "test")), \
                patch.object(migration, "download", return_value=b"identical"):
            before, _ = final.database_snapshot(engine)
            # Exercise the general copy algorithm against isolated fixtures only.
            migration.migrate(engine, self.origin, "copy")
            self.assertEqual(len(files), 3)
            keys = {k.split("/")[0] + k.split(".")[-1]: "/media/" + k for k in files}
            public = keys["lesson-imagespng"]
            private = keys["student-profile-imagespng"]
            current = {self.loc: json.dumps([public, public, public, keys["lesson-imageswebp"]]),
                       ("student", 2, "profile_image_url"): private}
            result = audit.reconcile(current, {}, before, final.slots, (0, 0, 4, 2))
            self.assertEqual(result["recovered_source_target_pairs"], 4)
            self.assertEqual(result["reference_occurrences"], 5)
            self.assertEqual(result["unique_keys"], 3)
            self.assertEqual(result["distinct_pair_collapses"], 1)
            self.assertEqual(result["groups"][0]["distinct_recovered_pairs"], 2)
            self.assertTrue(result["complete_structural_mapping"])
            self.assertNotIn(self.origin, json.dumps(result))
            current["student", 2, "profile_image_url"] = public
            unsafe = audit.reconcile(current, {}, before, final.slots, (0, 0, 4, 2))
            self.assertEqual(unsafe["diagnostics"]["privacy_mismatches"], 1)
            self.assertFalse(unsafe["complete_structural_mapping"])

    def test_56_to_44_cannot_be_proven_from_occurrences(self):
        keys = [f"/media/lesson-images/{i:064x}.png" for i in range(44)]
        values, backup = {}, {}
        for i in range(55):
            loc = ("lesson_slide", i, "activity_json")
            indices = [i, 55] if i == 0 else [i]
            values[loc] = json.dumps([keys[k % 44] for k in indices])
            backup[loc] = json.dumps([self.base + str(k) + ".png" for k in indices])
        partial = audit.reconcile(values, {(0, self.loc[2]): backup["lesson_slide", 0, self.loc[2]]},
                                  None, final.slots, final.EXPECTED)
        self.assertEqual(partial["unique_keys"], 44)
        self.assertEqual(partial["unique_fields"], 55)
        self.assertEqual(partial["reference_occurrences"], 56)
        self.assertEqual(partial["recovered_source_target_pairs"], 2)
        self.assertFalse(partial["complete_structural_mapping"])
        full = audit.reconcile(values, {}, backup, final.slots, final.EXPECTED)
        self.assertEqual(full["distinct_pair_collapses"], 12)
        self.assertTrue(full["complete_structural_mapping"])
        self.assertFalse(full["original_general_hash_manifest"])

    def test_case_and_redaction(self):
        value = "/static/images/questions/g1_a1_basket.png?token=secret"
        result = audit.question_path(value, final.ROOT)
        self.assertEqual(result["state"], "case-mismatch")
        self.assertNotIn("secret", json.dumps(result))
        hidden = audit.question_path("/static/images/questions/student-name.png", final.ROOT)
        self.assertNotIn("student-name", json.dumps(hidden))
        self.assertEqual(hidden["state"], "absent-at-path")

    def test_provider_checks_do_not_follow_arbitrary_urls(self):
        with patch.object(audit.requests, "head") as head:
            for value in ("https://example.org/secret.png", "https://127.0.0.1/private",
                          "https://youtube.com.evil.invalid/watch?v=abcdefghijk",
                          "https://user@youtube.com/watch?v=abcdefghijk", "http://youtu.be/abcdefghijk"):
                audit.external(value, probe=True)
            head.assert_not_called()
            head.return_value.__enter__.return_value.status_code = 302
            report = audit.external("https://youtu.be/abcdefghijk?token=secret", probe=True)
            self.assertEqual(report["availability"], "redirect")
            self.assertFalse(head.call_args.kwargs["allow_redirects"])
            self.assertNotIn("secret", str(head.call_args))

    def test_railway_failure_never_selects_legacy_storage(self):
        with patch.dict(os.environ, {"RAILWAY_SERVICE_ID": "test", "SUPABASE_URL": self.origin}, clear=True):
            self.assertTrue(media.enabled())
            with patch.object(media, "storage", side_effect=OSError("storage outage")):
                url, error = media.upload("question-images", "test.png", b"test")
                self.assertIsNone(url)
                self.assertTrue(error)
