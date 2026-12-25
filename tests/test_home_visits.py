import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from flask import Flask, session, request
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

import home_visits as hv


@pytest.fixture
def system(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "admin@example.test")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-only-private-password")
    monkeypatch.setattr(hv, "now", lambda: datetime(2027, 1, 1, 8))
    app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / "templates"))
    app.config.update(TESTING=True, SECRET_KEY="test-only-signing-key-longer-than-32", SQLALCHEMY_DATABASE_URI="sqlite://")
    db = SQLAlchemy(app)

    class Student(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        name = db.Column(db.String)
        grade = db.Column(db.String)
        medium = db.Column(db.String)
        username = db.Column(db.String, unique=True)
        email = db.Column(db.String)
        parent_email = db.Column(db.String)
        mobile = db.Column(db.String)
        whatsapp_number = db.Column(db.String)
        school_id = db.Column(db.Integer)
        password_hash = db.Column(db.String)
        force_password_change = db.Column(db.Boolean, default=False)

    class Teacher(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        name = db.Column(db.String)
        email = db.Column(db.String, unique=True)
        password_hash = db.Column(db.String)

    def phone(raw):
        if raw and len(raw) == 10 and raw.startswith("07") and raw.isdigit():
            return "+94" + raw[1:], None
        if raw and len(raw) == 12 and raw.startswith("+947") and raw[1:].isdigit():
            return raw, None
        return None, "Invalid phone"

    Enrollment, Visit, Fee = hv.register_home_visits(app, db, Student, Teacher, phone,
                                                      lambda sid: f"SLIS2027{sid:05d}")
    with app.app_context():
        db.create_all()
        db.session.add_all([Teacher(name="Teacher A", email="a@example.test", password_hash=generate_password_hash("test-teacher-one-password")),
                            Teacher(name="Teacher B", email="b@example.test", password_hash=generate_password_hash("test-teacher-two-password")),
                            Student(name="Existing")])
        db.session.commit()
    # Use the same credential check and login marker as the real app.
    @app.post("/admin-login")
    def admin_login():
        if request.form.get("password") != os.environ["ADMIN_PASSWORD"]:
            return "", 401
        session["admin_logged_in"] = True
        hv.mark_admin_login()
        return "", 200

    @app.post("/teacher-login")
    def teacher_login():
        teacher = Teacher.query.filter_by(email=request.form.get("email")).first()
        if not teacher or not check_password_hash(teacher.password_hash, request.form.get("password", "")):
            return "", 401
        session["teacher_logged_in"] = True
        session["teacher_id"] = teacher.id
        hv.mark_teacher_login(teacher)
        return "", 200

    return app, db, Enrollment, Visit, Fee, Teacher


def admin(app):
    client = app.test_client()
    assert client.post("/admin-login", data={"password": "test-only-private-password"}).status_code == 200
    response = client.get("/home-visits/")
    assert response.status_code == 200
    assert b"200" in response.data
    assert "no-store" in response.headers["Cache-Control"]
    return client


def post(client, url, **kwargs):
    with client.session_transaction() as sess:
        token = sess["home_visit_csrf"]
    return client.post(url, data=dict(csrf_token=token, **kwargs), follow_redirects=True)


def enroll(client, name="Pupil A", **kwargs):
    data = dict(name=name, guardian="Guardian", phone="0700000000", address="Private test address",
                zone="Homagama", consent="yes")
    data.update(kwargs)
    response = post(client, "/home-visits/enrolments", **data)
    assert response.status_code == 200
    return response


def assign(client, eid=1, teacher=1, stage="Enrolled"):
    response = post(client, f"/home-visits/enrolments/{eid}/assignment", teacher_id=teacher, stage=stage)
    assert response.status_code == 200
    return response


def schedule(client, eid=1, starts_at="2027-02-01T16:00", **kwargs):
    data = dict(kind="Revision", starts_at=starts_at, duration=120, week=1)
    data.update(kwargs)
    return post(client, f"/home-visits/enrolments/{eid}/schedule", **data)


def test_admin_pipeline_and_atomic_schedule(system):
    app, db, Enrollment, Visit, Fee, _ = system
    c = admin(app)
    assert b"Private test address" in enroll(c, student_id=1).data
    assert b"Assignment and programme stage saved" in assign(c).data
    assert b"16 weekly visits scheduled" in schedule(c, series="yes").data
    with app.app_context():
        assert Enrollment.query.one().student_id == 1
        visits = Visit.query.order_by(Visit.starts_at).all()
        assert len(visits) == 16
        assert [v.week for v in visits] == list(range(1, 17))
        assert visits[15].starts_at - visits[0].starts_at == timedelta(weeks=15)
    # 30-minute buffer and all-or-nothing across a plan.
    enroll(c, "Pupil B")
    assign(c, eid=2)
    conflict = schedule(c, eid=2, starts_at="2027-02-01T18:15", series="yes")
    assert b"Timetable conflict" in conflict.data
    with app.app_context():
        assert Visit.query.count() == 16
    assert b"Visit scheduled" in schedule(c, eid=2, starts_at="2027-02-01T18:30").data
    conflict = assign(c, eid=1, teacher=2)
    assert b"Cancel or complete scheduled visits" in conflict.data
    assert b"Monthly fee record saved" in post(c, "/home-visits/enrolments/1/fees", month="2027-02", due=12000, received=5000).data
    with app.app_context():
        assert Fee.query.one().due - Fee.query.one().received == 7000


def test_teacher_isolation_record_and_report(system, monkeypatch):
    app, db, Enrollment, Visit, Fee, _ = system
    c = admin(app)
    enroll(c)
    assign(c, stage="Interested")
    assert b"Visit scheduled" in schedule(c, starts_at="2027-01-02T10:00", kind="Diagnostic").data
    for email, password, visible in [
        ("b@example.test", "test-teacher-two-password", False),
        ("a@example.test", "test-teacher-one-password", True)
    ]:
        t = app.test_client()
        t.post("/teacher-login", data={"email": email, "password": password})
        page = t.get("/home-visits/teacher")
        assert page.status_code == 200
        assert (b"Private test address" in page.data) == visible
        assert t.get("/home-visits/enrolments/1/report").status_code == 403
        if not visible:
            assert post(t, "/home-visits/teacher/visits/1", status="Completed", score=75, progress="test", guardian_present="yes").status_code == 404
        else:
            assert post(t, "/home-visits/teacher/visits/1", status="Completed", score=75, progress="test", guardian_present="yes").status_code == 409
            monkeypatch.setattr(hv, "now", lambda: datetime(2027, 1, 2, 12))
            assert b"Confirm a parent/guardian" in post(t, "/home-visits/teacher/visits/1", status="Completed", score=75, progress="test").data
            assert b"Visit record saved" in post(t, "/home-visits/teacher/visits/1", status="Completed", score=75, progress="Double entry", next_steps="Practice", guardian_present="yes").data
            assert post(t, "/home-visits/teacher/visits/1", status="Completed", score=80, progress="test", guardian_present="yes").status_code == 409
    with app.app_context():
        assert Visit.query.one().score == 75
        assert Enrollment.query.one().stage == "Diagnostic completed"
    report = c.get("/home-visits/enrolments/1/report?month=2027-01")
    assert report.status_code == 200
    assert b"75%" in report.data and b"Double entry" in report.data
    assert b"Private test address" not in report.data


def test_auth_csrf_consent_and_insecure_config(system, monkeypatch):
    app, db, Enrollment, Visit, Fee, _ = system
    anon = app.test_client()
    assert anon.get("/home-visits/").status_code == 403
    with anon.session_transaction() as s:
        s["admin_logged_in"] = True
    assert anon.get("/home-visits/").status_code == 403
    with anon.session_transaction() as s:
        s["teacher_logged_in"] = True
        s["teacher_id"] = 1
    assert anon.get("/home-visits/teacher").status_code == 403
    c = admin(app)
    assert c.post("/home-visits/enrolments", data={"name": "bad"}).status_code == 400
    result = post(c, "/home-visits/enrolments", name="No consent")
    assert b"permission" in result.data
    with app.app_context():
        assert Enrollment.query.count() == 0
    monkeypatch.setenv("ADMIN_PASSWORD", "admin123")
    assert c.get("/home-visits/").status_code == 503


def test_duplicate_revision_cancel_and_fee_validation(system):
    app, db, Enrollment, Visit, Fee, _ = system
    c = admin(app)
    enroll(c)
    assign(c)
    schedule(c)
    assert b"already scheduled" in schedule(c, starts_at="2027-02-02T16:00").data
    assert post(c, "/home-visits/visits/1/cancel").status_code == 200
    assert b"Visit scheduled" in schedule(c, starts_at="2027-02-02T16:00").data
    assert b"must be between" in post(c, "/home-visits/enrolments/1/fees", month="2027-02", due=1000, received=2000).data
    with app.app_context():
        assert Fee.query.count() == 0
        assert Visit.query.count() == 2


def test_create_student_login_and_link_atomically(system):
    app, db, Enrollment, Visit, Fee, _ = system
    c = admin(app)
    enroll(c)
    payload = dict(medium="Sinhala", password="SyntheticPass123!", confirm_password="SyntheticPass123!", account_consent="yes")
    url = "/home-visits/enrolments/1/create-login"
    assert b"Create Student Login" in c.get("/home-visits/enrolments/1").data
    assert app.test_client().post(url, data=payload).status_code == 403
    assert c.post(url, data=payload).status_code == 400
    assert b"Confirm permission" in post(c, url, **dict(payload, account_consent="")).data
    assert b"matching temporary password" in post(c, url, **dict(payload, confirm_password="bad")).data
    response = post(c, url, **payload)
    assert b"Student login created and linked" in response.data
    assert b"SLIS202700002" in response.data
    assert b"SyntheticPass123!" not in response.data
    with app.app_context():
        row = db.session.get(Enrollment, 1)
        assert row.student.name == "Pupil A"
        assert row.student.grade == "AL" and row.student.medium == "Sinhala"
        assert row.student.mobile == "+94700000000"
        assert row.student.force_password_change
        assert row.student.password_hash != payload["password"]
        assert check_password_hash(row.student.password_hash, payload["password"])
        assert row.stage == "Interested"
        assert row.student.username == "SLIS202700002"
    assert b"already linked" in post(c, url, **payload).data
    enroll(c)
    assert b"already exists" in post(c, "/home-visits/enrolments/2/create-login", **payload).data
    with app.app_context():
        model = Enrollment.student.property.mapper.class_
        assert model.query.count() == 2
        assert db.session.get(Enrollment, 2).student_id is None


def test_legacy_student_listing_rejects_anonymous_before_query():
    import ast
    from flask import jsonify
    from unittest.mock import Mock
    path = Path(__file__).resolve().parents[1] / "app.py"
    tree = ast.parse(path.read_text())
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "get_students")
    node.decorator_list = []
    student_model = Mock()
    namespace = {"private_admin_authenticated": lambda: False, "jsonify": jsonify, "Student": student_model}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), namespace)
    app = Flask(__name__)
    with app.test_request_context("/students"):
        _, status = namespace["get_students"]()
    assert status == 403
    student_model.query.order_by.assert_not_called()
