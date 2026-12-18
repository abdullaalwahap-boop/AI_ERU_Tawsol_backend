"""POST /quiz/submit only writes an attempt row for a caller who may hold it.

The route used to take `student_id` from the request body and write a
QuizStudentAttempt with no authentication at all, so anyone who knew a session id
could create a result row for any student. The guard added here requires an
authenticated caller: a student may record their own attempt (and must be enrolled
in the quiz's course), and staff may record an attempt for an enrolled student only
on a course they teach. A staff grading preview without a student id writes no row.
"""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.db.base import Base
from app.db.database import get_db
from app.core.security import create_access_token, hash_password
from app.models.user import User, UserType
from app.models.material import Material, MaterialStudent, MaterialTeacher
from app.models.quiz_log import QuizLog, QuizStudentAttempt
from app.services.quiz_service.session import create_session, _StoredQuestion

DR_TEACHING = 20      # teaches C1
DR_OUTSIDER = 21      # teaches nothing
STU_ENROLLED = 30     # enrolled in C1
STU_ENROLLED_OTHER = 31
STU_NOT_ENROLLED = 32


@pytest.fixture
def quiz_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    prev = app.dependency_overrides.get(get_db)

    def _db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _db

    db = TestingSession()
    db.add_all([
        UserType(code="DR", description="Doctor"),
        UserType(code="TA", description="Teaching Assistant"),
        UserType(code="ADM", description="Admin"),
        UserType(code="STU", description="Student"),
        User(user_id=DR_TEACHING, uni_code="DR20", name="Dr Khaled", email="dr20@we.edu.eg",
             password=hash_password("DrPass#2026!"), type_code="DR", level=0),
        User(user_id=DR_OUTSIDER, uni_code="DR21", name="Dr Mona", email="dr21@we.edu.eg",
             password=hash_password("DrPass#2026!"), type_code="DR", level=0),
        User(user_id=STU_ENROLLED, uni_code="STU30", name="Nour", email="stu30@we.edu.eg",
             password=hash_password("StuPass#2026!"), type_code="STU", level=2),
        User(user_id=STU_ENROLLED_OTHER, uni_code="STU31", name="Omar", email="stu31@we.edu.eg",
             password=hash_password("StuPass#2026!"), type_code="STU", level=2),
        User(user_id=STU_NOT_ENROLLED, uni_code="STU32", name="Sara", email="stu32@we.edu.eg",
             password=hash_password("StuPass#2026!"), type_code="STU", level=2),
        Material(material_id="C1", name="Networking Fundamentals", description="OSI", duration=40),
        MaterialStudent(material_id="C1", user_id=STU_ENROLLED),
        MaterialStudent(material_id="C1", user_id=STU_ENROLLED_OTHER),
        MaterialTeacher(material_id="C1", user_id=DR_TEACHING),
    ])
    db.commit()
    db.close()

    try:
        yield TestingSession
    finally:
        if prev is not None:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)


def _questions():
    return [
        _StoredQuestion(id=1, question="What is TCP?", options={"A": "Protocol", "B": "Cable", "C": "Device", "D": "None"},
                        correct="A", explanation="TCP is a transport layer protocol."),
        _StoredQuestion(id=2, question="What is IP?", options={"A": "Format", "B": "Protocol", "C": "Router", "D": "None"},
                        correct="B", explanation="IP is a network protocol."),
    ]


def _session(quiz_db, course_id="C1", owner_id=None):
    """Create a live quiz session, with a matching QuizLog when a course is given."""
    session_id = create_session(file_id=1, questions=_questions())
    if course_id is not None:
        db = quiz_db()
        try:
            db.add(QuizLog(
                session_id=session_id,
                user_id=owner_id,
                course_id=course_id,
                file_id=1,
                topic="OSI 7-Layers",
                questions_json=json.dumps([{"id": 1, "question": "What is TCP?", "correct": "A"},
                                           {"id": 2, "question": "What is IP?", "correct": "B"}]),
            ))
            db.commit()
        finally:
            db.close()
    return session_id


def _auth(user_id, role="STU"):
    return {"Authorization": f"Bearer {create_access_token({'sub': str(user_id), 'type': role})}"}


def _answers():
    return {"1": "A", "2": "C"}  # one right, one wrong


def _attempts(quiz_db):
    db = quiz_db()
    try:
        return [(a.student_id, a.score) for a in db.query(QuizStudentAttempt).all()]
    finally:
        db.close()


def test_anonymous_submit_is_refused_and_writes_nothing(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post("/quiz/submit", json={
        "session_id": session_id, "answers": _answers(), "student_id": STU_ENROLLED,
    })
    assert res.status_code in (401, 403), res.text
    assert _attempts(quiz_db) == []


def test_anonymous_submit_without_a_student_id_is_refused(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post("/quiz/submit", json={"session_id": session_id, "answers": _answers()})
    assert res.status_code in (401, 403), res.text
    assert _attempts(quiz_db) == []


def test_a_student_records_their_own_attempt_without_naming_themselves(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers()},
        headers=_auth(STU_ENROLLED),
    )
    assert res.status_code == 200, res.text
    assert res.json()["correct_count"] == 1
    assert _attempts(quiz_db) == [(STU_ENROLLED, 50.0)]


def test_a_student_may_name_themselves(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers(), "student_id": STU_ENROLLED},
        headers=_auth(STU_ENROLLED),
    )
    assert res.status_code == 200, res.text
    assert _attempts(quiz_db) == [(STU_ENROLLED, 50.0)]


def test_a_student_cannot_record_an_attempt_for_a_classmate(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers(), "student_id": STU_ENROLLED_OTHER},
        headers=_auth(STU_ENROLLED),
    )
    assert res.status_code == 403, res.text
    assert "طالب آخر" in res.json()["detail"]
    assert _attempts(quiz_db) == []


def test_a_student_outside_the_course_cannot_record_an_attempt(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers()},
        headers=_auth(STU_NOT_ENROLLED),
    )
    assert res.status_code == 403, res.text
    assert "غير مسجل" in res.json()["detail"]
    assert _attempts(quiz_db) == []


def test_a_teacher_records_an_attempt_for_an_enrolled_student_on_their_course(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers(), "student_id": STU_ENROLLED},
        headers=_auth(DR_TEACHING, "DR"),
    )
    assert res.status_code == 200, res.text
    assert _attempts(quiz_db) == [(STU_ENROLLED, 50.0)]


def test_a_teacher_outside_the_course_cannot_record_an_attempt(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers(), "student_id": STU_ENROLLED},
        headers=_auth(DR_OUTSIDER, "DR"),
    )
    assert res.status_code == 403, res.text
    assert _attempts(quiz_db) == []


def test_a_teacher_cannot_record_an_attempt_for_a_student_outside_the_course(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers(), "student_id": STU_NOT_ENROLLED},
        headers=_auth(DR_TEACHING, "DR"),
    )
    assert res.status_code == 422, res.text
    assert _attempts(quiz_db) == []


def test_a_teacher_cannot_record_an_attempt_for_a_staff_account(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers(), "student_id": DR_OUTSIDER},
        headers=_auth(DR_TEACHING, "DR"),
    )
    assert res.status_code == 422, res.text
    assert _attempts(quiz_db) == []


def test_a_teacher_preview_without_a_student_id_writes_no_attempt(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers()},
        headers=_auth(DR_TEACHING, "DR"),
    )
    assert res.status_code == 200, res.text
    assert res.json()["score_percentage"] == 50.0
    assert _attempts(quiz_db) == []


def test_staff_cannot_write_an_attempt_on_a_quiz_with_no_course(quiz_db):
    session_id = _session(quiz_db, course_id=None)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers(), "student_id": STU_ENROLLED},
        headers=_auth(DR_TEACHING, "DR"),
    )
    assert res.status_code == 403, res.text
    assert _attempts(quiz_db) == []


def test_a_student_records_their_own_attempt_on_a_quiz_with_no_course(quiz_db):
    session_id = _session(quiz_db, course_id=None)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers()},
        headers=_auth(STU_ENROLLED),
    )
    assert res.status_code == 200, res.text
    assert _attempts(quiz_db) == [(STU_ENROLLED, 50.0)]


def test_a_token_for_a_user_who_no_longer_exists_is_refused(quiz_db):
    session_id = _session(quiz_db)
    res = TestClient(app).post(
        "/quiz/submit",
        json={"session_id": session_id, "answers": _answers()},
        headers=_auth(999),
    )
    assert res.status_code == 404, res.text
    assert _attempts(quiz_db) == []
