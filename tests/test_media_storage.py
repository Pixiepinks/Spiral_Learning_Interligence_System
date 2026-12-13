import io
import unittest
from unittest.mock import patch

import sqlalchemy as sa
from botocore.exceptions import ClientError

import media_storage as media
import migrate_media as migration


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.objects = {}
        self.enterContext(patch.object(media, "storage", return_value=(self, "test")))

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    def test_upload_and_key_boundaries(self):
        path, error = media.upload("lesson-images", "photo.JPG", b"photo")
        self.assertIsNone(error)
        self.assertEqual(self.objects[path.removeprefix("/media/")], b"photo")
        name = "a" * 32
        for folder in ("unknown", "lesson-images/../payment-proofs", "lesson-images"):
            self.assertFalse(media.valid_key(f"{folder}/{name}.pdf"))
        self.assertTrue(media.valid_key(f"payment-proofs/{name}.pdf"))
        self.assertFalse(media.valid_key(f"lesson-images/../payment-proofs/{name}.png"))

    def test_corrupt_destination_never_overwritten(self):
        path = media.copy_verified("lesson-audio", "audio.mp3", b"song")
        key = path.removeprefix("/media/")
        self.objects[key] = b"bad"
        with self.assertRaises(ValueError):
            media.copy_verified("lesson-audio", "audio.mp3", b"song")
        self.assertEqual(self.objects[key], b"bad")

    def test_migration_and_retry(self):
        # Only the test fixture uses an in-memory SQL engine.
        engine = sa.create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        fields = {"lesson_slide": "activity_json", "student": "profile_image_url"}
        origin = "https://test.invalid"
        base = origin + "/storage/v1/object/public/"
        activity = '{"image":"' + base + 'lesson-images/object.png","score":8}'
        profile = base + "student-profile-images/person.png"
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE lesson_slide(id INTEGER PRIMARY KEY, activity_json TEXT)")
            conn.exec_driver_sql("CREATE TABLE student(id INTEGER PRIMARY KEY, profile_image_url TEXT, grade INTEGER)")
            conn.exec_driver_sql("INSERT INTO lesson_slide VALUES (1, ?)", (activity,))
            conn.exec_driver_sql("INSERT INTO student VALUES (2, ?, 6)", (profile,))

        def values():
            with engine.connect() as conn:
                return conn.exec_driver_sql(
                    "SELECT activity_json, profile_image_url, grade FROM lesson_slide CROSS JOIN student"
                ).one()

        with patch.object(migration, "FIELDS", fields), patch.object(migration, "download") as download:
            migration.migrate(engine, origin, "plan")
            download.assert_not_called()
            download.side_effect = [b"img", ValueError()]
            with self.assertRaises(ValueError):
                migration.migrate(engine, origin, "apply")
            self.assertEqual(tuple(values()), (activity, profile, 6))
            download.side_effect = None
            download.return_value = b"img"
            migration.migrate(engine, origin, "copy")
            self.assertEqual(tuple(values()), (activity, profile, 6))
            migration.migrate(engine, origin, "apply")
            updated = values()
            self.assertIn('/media/lesson-images/', updated[0])
            self.assertIn('"score":8', updated[0])
            self.assertTrue(updated[1].startswith("/media/student-profile-images/"))
            self.assertEqual(updated[2], 6)
            migration.migrate(engine, origin, "apply")
            self.assertEqual(updated, values())
            self.assertEqual(len(self.objects), 2)
