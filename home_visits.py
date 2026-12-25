"""Private, in-person 2027 Accounting programme (not online subscriptions)."""
import hashlib
import hmac
import os
import secrets
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from flask import (Blueprint, abort, current_app, flash, redirect, render_template,
                   request, session, url_for)
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

ZONES = ("Homagama", "Kottawa", "Maharagama", "Kaduwela", "Piliyandala", "Nugegoda", "Padukka", "Other")
STAGES = ("Interested", "Diagnostic completed", "Enrolled", "Paused", "Completed", "Withdrawn")
KINDS = ("Diagnostic", "Revision", "Mock exam")
OUTCOMES = ("Scheduled", "Completed", "Missed", "Cancelled")
TOPICS = (
    "Introduction to accounting", "Accounting equation", "Double entry",
    "Books of prime entry and ledger", "Accounting concepts",
    "Sole trader financial statements", "Manufacturing accounts",
    "Non-profit organisations", "Incomplete records", "Partnerships",
    "Company financial statements", "Accounting standards", "Accounting ratios",
    "Management accounting", "Cost behaviour and CVP", "Capital investment",
)
TZ = ZoneInfo("Asia/Colombo")


def now():
    return datetime.now(TZ).replace(tzinfo=None)


def secure_config():
    key = current_app.secret_key
    password = os.environ.get("ADMIN_PASSWORD", "")
    return (isinstance(key, (str, bytes)) and len(key) >= 32
            and key not in ("dev-secret-key-change-me", b"dev-secret-key-change-me")
            and len(password) >= 16 and password != "admin123"
            and bool(os.environ.get("ADMIN_EMAIL")))


def signature(value):
    key = current_app.secret_key
    if isinstance(key, str):
        key = key.encode()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def mark_admin_login():
    session.pop("home_visit_admin", None)
    if secure_config():
        session["home_visit_admin"] = signature("home-visit-admin:" + os.environ["ADMIN_EMAIL"] + ":" + os.environ["ADMIN_PASSWORD"])


def mark_teacher_login(teacher):
    session.pop("home_visit_teacher", None)
    if teacher and secure_config():
        session["home_visit_teacher"] = signature(f"home-visit-teacher:{teacher.id}:{teacher.password_hash}")


def private_admin_authenticated():
    return (session.get("admin_logged_in") is True and secure_config()
            and hmac.compare_digest(session.get("home_visit_admin", ""),
                signature("home-visit-admin:" + os.environ["ADMIN_EMAIL"] + ":" + os.environ["ADMIN_PASSWORD"])))


def register_home_visits(app, db, Student, Teacher, normalize_phone, generate_username):
    bp = Blueprint("home_visits", __name__, url_prefix="/home-visits")

    class Enrollment(db.Model):
        __tablename__ = "home_visit_enrollment"
        id = db.Column(db.Integer, primary_key=True)
        student_id = db.Column(db.Integer, db.ForeignKey("student.id", ondelete="SET NULL"), unique=True)
        teacher_id = db.Column(db.Integer, db.ForeignKey("teacher.id", ondelete="RESTRICT"), index=True)
        name = db.Column(db.String(120), nullable=False)
        guardian = db.Column(db.String(120), nullable=False)
        phone = db.Column(db.String(30), nullable=False)
        address = db.Column(db.String(500), nullable=False)
        zone = db.Column(db.String(40), nullable=False, index=True)
        stage = db.Column(db.String(32), nullable=False, default="Interested", index=True)
        consent_at = db.Column(db.DateTime, nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, default=now)
        teacher = db.relationship(Teacher)
        student = db.relationship(Student)

    class Visit(db.Model):
        __tablename__ = "home_visit_session"
        id = db.Column(db.Integer, primary_key=True)
        enrollment_id = db.Column(db.Integer, db.ForeignKey("home_visit_enrollment.id", ondelete="RESTRICT"), nullable=False, index=True)
        teacher_id = db.Column(db.Integer, db.ForeignKey("teacher.id", ondelete="RESTRICT"), nullable=False, index=True)
        starts_at = db.Column(db.DateTime, nullable=False, index=True)
        ends_at = db.Column(db.DateTime, nullable=False)
        kind = db.Column(db.String(20), nullable=False)
        week = db.Column(db.Integer)
        topic = db.Column(db.String(150), nullable=False)
        status = db.Column(db.String(20), nullable=False, default="Scheduled")
        score = db.Column(db.Integer)
        progress = db.Column(db.String(1000))
        next_steps = db.Column(db.String(1000))
        guardian_present = db.Column(db.Boolean, nullable=False, default=False)
        enrollment = db.relationship(Enrollment)
        teacher = db.relationship(Teacher)
        __table_args__ = (db.CheckConstraint("ends_at > starts_at"),
                          db.CheckConstraint("score IS NULL OR (score >= 0 AND score <= 100)"))

    class Fee(db.Model):
        __tablename__ = "home_visit_fee"
        id = db.Column(db.Integer, primary_key=True)
        enrollment_id = db.Column(db.Integer, db.ForeignKey("home_visit_enrollment.id", ondelete="RESTRICT"), nullable=False)
        month = db.Column(db.Date, nullable=False)
        due = db.Column(db.Integer, nullable=False)
        received = db.Column(db.Integer, nullable=False)
        updated_at = db.Column(db.DateTime, nullable=False, default=now, onupdate=now)
        __table_args__ = (db.UniqueConstraint("enrollment_id", "month"),
                          db.CheckConstraint("due >= 0 AND received >= 0 AND received <= due"))

    def admin_ok():
        return private_admin_authenticated()

    def teacher_identity():
        if session.get("teacher_logged_in") is not True or not secure_config():
            return None
        teacher = db.session.get(Teacher, session.get("teacher_id"))
        if teacher and hmac.compare_digest(session.get("home_visit_teacher", ""),
                                            signature(f"home-visit-teacher:{teacher.id}:{teacher.password_hash}")):
            return teacher
        return None

    @bp.before_request
    def gate():
        if not secure_config():
            abort(503, "Home Visits requires a private SECRET_KEY (32+ characters), ADMIN_EMAIL and a private ADMIN_PASSWORD (16+ characters).")
        if request.endpoint in ("home_visits.teacher_page", "home_visits.record_visit"):
            if not teacher_identity():
                abort(403, "Sign in with your individual teacher account.")
        elif not admin_ok():
            if session.get("admin_logged_in") is True:
                abort(403, "Sign out and sign in again with the private administrator account.")
            abort(403)
        if request.method == "POST":
            token = session.get("home_visit_csrf", "")
            if not token or not hmac.compare_digest(token, request.form.get("csrf_token", "")):
                abort(400, "Invalid form token. Reload the page.")

    @bp.after_request
    def protect(response):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    def render(template, **kwargs):
        if "home_visit_csrf" not in session:
            session["home_visit_csrf"] = secrets.token_urlsafe(32)
        return render_template(template, csrf=session["home_visit_csrf"], zones=ZONES,
                               stages=STAGES, topics=TOPICS, kinds=KINDS, outcomes=OUTCOMES,
                               today=now().date(), **kwargs)

    def field(key, limit, required=True):
        value = request.form.get(key, "").strip()
        if len(value) > limit or (required and not value):
            raise ValueError(f"Enter a valid {key.replace('_', ' ')} (maximum {limit} characters).")
        return value

    def integer(key, low, high, optional=False):
        value = request.form.get(key, "")
        if not value and optional:
            return None
        try:
            value = int(value)
        except ValueError:
            raise ValueError(f"Enter a whole number for {key}.") from None
        if not low <= value <= high:
            raise ValueError(f"{key} must be between {low} and {high}.")
        return value

    def get_enrollment(eid, lock=False):
        query = Enrollment.query.filter_by(id=eid)
        if lock:
            query = query.with_for_update()
        return query.first_or_404()

    def failure(error, endpoint, **kwargs):
        db.session.rollback()
        flash(str(error) if isinstance(error, ValueError) else "Unable to save: a conflicting record exists. Refresh and try again.", "error")
        return redirect(url_for(endpoint, **kwargs), code=303)

    @bp.get("/")
    def dashboard():
        zone = request.args.get("zone", "")
        stage = request.args.get("stage", "")
        query = Enrollment.query
        if zone in ZONES:
            query = query.filter_by(zone=zone)
        if stage in STAGES:
            query = query.filter_by(stage=stage)
        records = query.order_by(Enrollment.zone, Enrollment.name).all()
        counts = {s: Enrollment.query.filter_by(stage=s).count() for s in STAGES}
        upcoming = Visit.query.filter(Visit.status == "Scheduled", Visit.starts_at >= now()).order_by(Visit.starts_at).limit(25).all()
        overdue = Visit.query.filter(Visit.status == "Scheduled", Visit.ends_at < now()).count()
        current_month = now().date().replace(day=1)
        fee_due, fee_received = db.session.query(db.func.coalesce(db.func.sum(Fee.due), 0),
                    db.func.coalesce(db.func.sum(Fee.received), 0)).filter(Fee.month == current_month).one()
        completed_visits = Visit.query.filter_by(status="Completed").count()
        teachers = Teacher.query.order_by(Teacher.name).all()
        loads = dict(db.session.query(Enrollment.teacher_id, db.func.count(Enrollment.id))
                     .filter(Enrollment.stage == "Enrolled").group_by(Enrollment.teacher_id).all())
        return render("home_visit_dashboard.html", records=records, counts=counts, upcoming=upcoming,
                      overdue=overdue, teachers=teachers, loads=loads, zone=zone, stage=stage,
                      fee_due=fee_due, fee_received=fee_received, completed_visits=completed_visits)

    @bp.post("/teachers")
    def create_teacher():
        try:
            name = field("name", 120)
            email = field("email", 120).lower()
            password = field("password", 128)
            if "@" not in email or len(password) < 16:
                raise ValueError("Use a valid email and a private password of at least 16 characters.")
            if Teacher.query.filter(db.func.lower(Teacher.email) == email).first():
                raise ValueError("That teacher account already exists; assign it from the list.")
            db.session.add(Teacher(name=name, email=email, password_hash=generate_password_hash(password)))
            db.session.commit()
            flash("Individual teacher account created. Share login details privately.", "success")
        except (ValueError, IntegrityError) as exc:
            return failure(exc, "home_visits.dashboard")
        return redirect(url_for("home_visits.dashboard"), code=303)

    @bp.post("/enrolments")
    def create_enrollment():
        try:
            if request.form.get("consent") != "yes":
                raise ValueError("Confirm student/guardian permission before storing home contact details.")
            zone = field("zone", 40)
            if zone not in ZONES:
                raise ValueError("Select a service area.")
            student_id = integer("student_id", 1, 2147483647, optional=True)
            if student_id and not db.session.get(Student, student_id):
                raise ValueError("SLIS student ID not found.")
            row = Enrollment(name=field("name", 120), guardian=field("guardian", 120),
                             phone=field("phone", 30), address=field("address", 500),
                             zone=zone, student_id=student_id, consent_at=now())
            db.session.add(row)
            db.session.commit()
            flash("Student registered for the free diagnostic.", "success")
            return redirect(url_for("home_visits.detail", eid=row.id), code=303)
        except (ValueError, IntegrityError) as exc:
            return failure(exc, "home_visits.dashboard")

    @bp.get("/enrolments/<int:eid>")
    def detail(eid):
        row = get_enrollment(eid)
        visits = Visit.query.filter_by(enrollment_id=eid).order_by(Visit.starts_at).all()
        fees = Fee.query.filter_by(enrollment_id=eid).order_by(Fee.month.desc()).all()
        return render("home_visit_detail.html", row=row, visits=visits, fees=fees,
                      teachers=Teacher.query.order_by(Teacher.name).all())

    @bp.post("/enrolments/<int:eid>/create-login")
    def create_login(eid):
        row = get_enrollment(eid, lock=True)
        try:
            if row.student_id is not None:
                raise ValueError("An SLIS student is already linked. Use their existing login.")
            if row.stage in ("Completed", "Withdrawn"):
                raise ValueError("This programme registration is closed.")
            if request.form.get("account_consent") != "yes":
                raise ValueError("Confirm permission to create the student's account.")
            medium = field("medium", 20)
            if medium not in ("Sinhala", "English"):
                raise ValueError("Select Sinhala or English medium.")
            password = request.form.get("password", "")
            if not 12 <= len(password) <= 128 or password != request.form.get("confirm_password"):
                raise ValueError("Enter a matching temporary password of 12–128 characters.")
            phone, error = normalize_phone(row.phone)
            if error or not phone:
                raise ValueError("Update the guardian contact to a valid Sri Lankan WhatsApp number first.")
            # Phone may be shared by siblings. Never merge or overwrite accounts;
            # only flag a likely duplicate of the same named student.
            candidates = Student.query.filter(db.func.lower(Student.name) == row.name.lower()).all()
            for candidate in candidates:
                existing_phone, _ = normalize_phone(candidate.whatsapp_number or candidate.mobile)
                if existing_phone == phone:
                    raise ValueError("An account with this student's name and contact already exists. Confirm its ID in Manage Students and link it instead.")
            student = Student(name=row.name, grade="AL", medium=medium,
                              mobile=phone, whatsapp_number=phone, email=None,
                              parent_email=None, username=f"TMP-{uuid.uuid4().hex}",
                              school_id=None, password_hash=generate_password_hash(password),
                              force_password_change=True)
            db.session.add(student)
            db.session.flush()
            student.username = generate_username(student.id)
            row.student_id = student.id
            # Commit account and linkage together. Do not use the public registration
            # handler, which can send WhatsApp welcome and admin notifications.
            db.session.commit()
            flash("Student login created and linked. Share the username and temporary password privately. No WhatsApp message was sent.", "success")
        except (ValueError, IntegrityError) as exc:
            return failure(exc, "home_visits.detail", eid=eid)
        return redirect(url_for("home_visits.detail", eid=eid), code=303)

    @bp.post("/enrolments/<int:eid>/contact")
    def update_contact(eid):
        row = get_enrollment(eid, lock=True)
        try:
            if request.form.get("consent") != "yes":
                raise ValueError("Confirm permission for updated home contact details.")
            zone = field("zone", 40)
            if zone not in ZONES:
                raise ValueError("Select a service area.")
            student_id = integer("student_id", 1, 2147483647, optional=True)
            if student_id and not db.session.get(Student, student_id):
                raise ValueError("SLIS student ID not found.")
            row.name, row.guardian = field("name", 120), field("guardian", 120)
            row.phone, row.address = field("phone", 30), field("address", 500)
            row.zone, row.student_id, row.consent_at = zone, student_id, now()
            db.session.commit()
            flash("Contact details saved.", "success")
        except (ValueError, IntegrityError) as exc:
            return failure(exc, "home_visits.detail", eid=eid)
        return redirect(url_for("home_visits.detail", eid=eid), code=303)

    @bp.post("/enrolments/<int:eid>/assignment")
    def assign(eid):
        row = get_enrollment(eid, lock=True)
        try:
            stage = field("stage", 32)
            teacher_id = integer("teacher_id", 1, 2147483647, optional=True)
            if stage not in STAGES or (teacher_id and not db.session.get(Teacher, teacher_id)):
                raise ValueError("Select a valid programme stage and teacher.")
            if stage == "Enrolled" and not teacher_id:
                raise ValueError("Assign a teacher before enrolling.")
            pending = Visit.query.filter_by(enrollment_id=eid, status="Scheduled").count()
            if pending and (row.teacher_id != teacher_id or stage in ("Paused", "Completed", "Withdrawn")):
                raise ValueError("Cancel or complete scheduled visits before changing the teacher or ending the programme.")
            row.teacher_id, row.stage = teacher_id, stage
            db.session.commit()
            flash("Assignment and programme stage saved.", "success")
        except (ValueError, IntegrityError) as exc:
            return failure(exc, "home_visits.detail", eid=eid)
        return redirect(url_for("home_visits.detail", eid=eid), code=303)

    @bp.post("/enrolments/<int:eid>/schedule")
    def schedule(eid):
        row = get_enrollment(eid, lock=True)
        try:
            if not row.teacher_id or row.stage in ("Paused", "Completed", "Withdrawn"):
                raise ValueError("An active assignment is required.")
            # Serialize timetable writers for the same teacher, including across pupils.
            Teacher.query.filter_by(id=row.teacher_id).with_for_update().one()
            kind = field("kind", 20)
            if kind not in KINDS:
                raise ValueError("Select visit type.")
            if kind != "Diagnostic" and row.stage != "Enrolled":
                raise ValueError("Enroll the pupil before scheduling a paid revision or mock lesson.")
            start = datetime.strptime(request.form.get("starts_at", ""), "%Y-%m-%dT%H:%M")
            if start < now() or start.year not in (2026, 2027):
                raise ValueError("Choose a future date in the 2027 programme.")
            duration = integer("duration", 30, 180)
            series = request.form.get("series") == "yes"
            if series and kind != "Revision":
                raise ValueError("The 16-week series is for revision visits only.")
            week = integer("week", 1, 16) if kind == "Revision" and not series else None
            other_topic = field("topic", 150, required=False)
            for i in range(16 if series else 1):
                begins = start + timedelta(weeks=i)
                ends = begins + timedelta(minutes=duration)
                if ends.year > 2027 or ends.date() != begins.date():
                    raise ValueError("Visits must finish on the same day within the programme year.")
                # A 30-minute travel buffer is reserved on both sides for the teacher.
                overlap = Visit.query.filter(
                    Visit.status == "Scheduled",
                    db.or_(
                       db.and_(Visit.teacher_id == row.teacher_id,
                               Visit.starts_at < ends + timedelta(minutes=30),
                               Visit.ends_at > begins - timedelta(minutes=30)),
                       db.and_(Visit.enrollment_id == eid, Visit.starts_at < ends, Visit.ends_at > begins)
                    )).first()
                if overlap:
                    raise ValueError(f"Timetable conflict on {begins:%d %b %Y %H:%M}; no visits added.")
                n = i+1 if series else week
                if n and Visit.query.filter_by(enrollment_id=eid, kind="Revision", week=n).filter(Visit.status.in_(("Scheduled", "Completed"))).first():
                    raise ValueError(f"Revision week {n} is already scheduled or completed.")
                topic = TOPICS[n-1] if n else (other_topic or kind)
                db.session.add(Visit(enrollment_id=eid, teacher_id=row.teacher_id, starts_at=begins,
                                     ends_at=ends, kind=kind, week=n, topic=topic))
            db.session.commit()
            flash("16 weekly visits scheduled." if series else "Visit scheduled.", "success")
        except (ValueError, IntegrityError) as exc:
            return failure(exc, "home_visits.detail", eid=eid)
        return redirect(url_for("home_visits.detail", eid=eid), code=303)

    @bp.post("/visits/<int:vid>/cancel")
    def cancel(vid):
        # Same enrollment-first lock order as assignment and scheduling.
        visit = db.get_or_404(Visit, vid)
        row = get_enrollment(visit.enrollment_id, lock=True)
        db.session.refresh(visit)
        if visit.status != "Scheduled":
            abort(409, "Only a scheduled visit can be cancelled.")
        visit.status = "Cancelled"
        db.session.commit()
        return redirect(url_for("home_visits.detail", eid=row.id), code=303)

    @bp.get("/teacher")
    def teacher_page():
        teacher = teacher_identity()
        visits = Visit.query.join(Enrollment).filter(Visit.teacher_id == teacher.id,
                    Enrollment.teacher_id == teacher.id,
                    Enrollment.stage.notin_(("Paused", "Completed", "Withdrawn")),
                    Visit.status == "Scheduled").order_by(Visit.starts_at).all()
        history = Visit.query.join(Enrollment).filter(
                    Visit.teacher_id == teacher.id, Enrollment.teacher_id == teacher.id,
                    Enrollment.stage.notin_(("Paused", "Completed", "Withdrawn")),
                    Visit.status.in_(("Completed", "Missed"))).order_by(Visit.starts_at.desc()).all()
        latest_by_student = {}
        for past in history:
            latest_by_student.setdefault(past.enrollment_id, past)
        return render("home_visit_teacher.html", teacher=teacher, visits=visits, current=now(),
                      latest_by_student=latest_by_student)

    @bp.post("/teacher/visits/<int:vid>")
    def record_visit(vid):
        teacher = teacher_identity()
        visit = Visit.query.filter_by(id=vid, teacher_id=teacher.id).first_or_404()
        row = get_enrollment(visit.enrollment_id, lock=True)
        if row.teacher_id != teacher.id or row.stage in ("Paused", "Completed", "Withdrawn"):
            abort(404)
        db.session.refresh(visit)
        if visit.status != "Scheduled" or visit.starts_at > now():
            abort(409, "Only a started, scheduled visit can be recorded.")
        try:
            status = field("status", 20)
            if status not in ("Completed", "Missed"):
                raise ValueError("Select completed or missed.")
            present = request.form.get("guardian_present") == "yes"
            if status == "Completed" and not present:
                raise ValueError("Confirm a parent/guardian or designated responsible adult was present.")
            visit.status = status
            visit.guardian_present = present
            visit.score = integer("score", 0, 100, optional=status != "Completed" or visit.kind == "Revision") if status == "Completed" else None
            visit.progress = field("progress", 1000, required=True)
            visit.next_steps = field("next_steps", 1000, required=False)
            if visit.kind == "Diagnostic" and status == "Completed" and row.stage == "Interested":
                row.stage = "Diagnostic completed"
            db.session.commit()
            flash("Visit record saved.", "success")
        except (ValueError, IntegrityError) as exc:
            return failure(exc, "home_visits.teacher_page")
        return redirect(url_for("home_visits.teacher_page"), code=303)

    def month_input(value):
        try:
            parsed = datetime.strptime(value, "%Y-%m").date()
            if parsed.year not in (2026, 2027):
                raise ValueError()
            return parsed.replace(day=1)
        except (TypeError, ValueError):
            raise ValueError("Choose a month within the 2027 programme.") from None

    @bp.post("/enrolments/<int:eid>/fees")
    def save_fee(eid):
        get_enrollment(eid, lock=True)
        try:
            month = month_input(request.form.get("month"))
            due = integer("due", 0, 10000000)
            received = integer("received", 0, due)
            fee = Fee.query.filter_by(enrollment_id=eid, month=month).first()
            if fee is None:
                fee = Fee(enrollment_id=eid, month=month)
                db.session.add(fee)
            fee.due, fee.received = due, received
            db.session.commit()
            flash("Monthly fee record saved (no payment collected).", "success")
        except (ValueError, IntegrityError) as exc:
            return failure(exc, "home_visits.detail", eid=eid)
        return redirect(url_for("home_visits.detail", eid=eid), code=303)

    @bp.get("/enrolments/<int:eid>/report")
    def report(eid):
        row = get_enrollment(eid)
        try:
            month = month_input(request.args.get("month", now().strftime("%Y-%m")))
        except ValueError as exc:
            abort(400, str(exc))
        end = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
        visits = Visit.query.filter_by(enrollment_id=eid).filter(Visit.starts_at >= datetime.combine(month, datetime.min.time()),
                    Visit.starts_at < datetime.combine(end, datetime.min.time())).order_by(Visit.starts_at).all()
        counts = {s: sum(v.status == s for v in visits) for s in OUTCOMES}
        scored = [v for v in visits if v.status == "Completed" and v.score is not None]
        return render("home_visit_report.html", row=row, month=month, visits=visits, counts=counts,
                      latest=scored[-1] if scored else None)

    app.register_blueprint(bp)
    return Enrollment, Visit, Fee
