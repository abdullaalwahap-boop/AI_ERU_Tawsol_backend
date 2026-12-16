"""The game attempt write path is closed until the caller can be identified.

POST /api/v1/games/attempts used to write a score row for a student resolved from a
display name, with no authentication on the request. A row could therefore be created
for a student who never played, or attributed to the wrong student when a name did not
match. The route now refuses and writes nothing; the classroom round stays on the
teacher's device for the session. The quiz submission path is a different route and is
not covered here.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.db.base import Base
from app.db.database import get_db
from app.core.security import hash_password
from app.models.user import User, UserType
from app.models.material import Material, MaterialStudent
from app.models.quiz_log import QuizStudentAttempt


@pytest.fixture
def arena_db():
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
        UserType(code="STU", description="Student"),
        User(user_id=2, uni_code="ENG02", name="Eng. Khaled", email="eng@we.edu.eg",
             password=hash_password("EngPass#2026!"), type_code="DR", level=0),
        User(user_id=3, uni_code="STU03", name="Nour Student", email="nour@we.edu.eg",
             password=hash_password("StuPass#2026!"), type_code="STU", level=2),
        Material(material_id="C1", name="Networking Fundamentals", description="OSI", duration=40),
        MaterialStudent(material_id="C1", user_id=3),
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


def _attempt_body(name="Nour Student"):
    return {
        "student_name": name,
        "topic": "OSI 7-Layers",
        "points_earned": 1250,
        "accuracy": 95,
        "awarded_crown": True,
        "course_id": "C1",
    }


def test_the_write_path_refuses_and_says_so(arena_db):
    client = TestClient(app)
    res = client.post("/api/v1/games/attempts", json=_attempt_body())
    assert res.status_code == 410
    assert "لم تُحفظ" in res.json()["detail"]


def test_no_row_is_written_for_a_real_student_name(arena_db):
    client = TestClient(app)
    client.post("/api/v1/games/attempts", json=_attempt_body("Nour Student"))
    db = arena_db()
    try:
        assert db.query(QuizStudentAttempt).count() == 0
    finally:
        db.close()


def test_no_row_is_written_for_a_name_that_matches_nothing(arena_db):
    """The old resolution chain fell back to the first student account for an unknown name."""
    client = TestClient(app)
    client.post("/api/v1/games/attempts", json=_attempt_body("لا يوجد طالب بهذا الاسم"))
    db = arena_db()
    try:
        assert db.query(QuizStudentAttempt).count() == 0
    finally:
        db.close()


def test_the_ledger_does_not_gain_the_refused_attempt(arena_db):
    from app.core.security import create_access_token

    client = TestClient(app)
    client.post("/api/v1/games/attempts", json=_attempt_body())
    # The board is staff-only in this bundle, so the check is made as the TA who teaches C1.
    staff = create_access_token({"sub": "2", "type_code": "TA", "role": "teacher"})
    res = client.get("/api/v1/games/ledger", headers={"Authorization": f"Bearer {staff}"})
    assert res.status_code == 200
    assert not any(row["name"] == "Nour Student" for row in res.json()["ledger"])


def test_the_page_no_longer_submits_or_claims_a_school_record_save():
    import os
    path = os.path.join(os.path.dirname(__file__), "..", "app", "routers", "teacher_gateway.html")
    with open(path, "r", encoding="utf-8") as f:
        html = f.read()
    assert 'fetch("/api/v1/games/attempts"' not in html, "the page still posts to the closed write path"
    assert "سجل المدرسة" in html, "the completion note must say the result is not saved to the school record"
