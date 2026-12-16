"""The arena roster is staff-only, and 401 is not 403.

At the deployed source the route carried no dependency, the router carried none, and no
middleware enforced authentication, so `GET /api/v1/games/students/{id}` answered a request
with no credential at all and returned persisted student rows.
"""

from types import SimpleNamespace

from fastapi import HTTPException, Response

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.models.material import Material, MaterialStudent
from app.models.user import User, UserType
from app.routers.edugame import get_game_students

SCHOOL = "WE-SUZ"


@pytest.fixture()
def db():
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    session.add_all([
        UserType(code="DR", description="Doctor"), UserType(code="STU", description="Student"),
        User(user_id=2, uni_code="DR002", name="د. سلمى", email="dr2@we.edu.eg",
             password="x", type_code="DR", level=100),
        User(user_id=3, uni_code="10524311", name="نور حسن", email="n1@we.edu.eg",
             password="x", type_code="STU", level=1),
        User(user_id=4, uni_code="10524312", name="سارة عمر", email="s2@we.edu.eg",
             password="x", type_code="STU", level=1),
        Material(material_id="NET01", name="شبكات", duration=3),
        MaterialStudent(material_id="NET01", user_id=3),
        User(user_id=9, uni_code="DR009", name="أ. آخر", email="other@we.edu.eg",
             password="x", type_code="DR", level=100),
    ])
    from app.models.material import MaterialTeacher
    session.add(MaterialTeacher(material_id="NET01", user_id=2))
    session.commit()
    yield session
    session.close()


def test_the_route_carries_a_staff_guard():
    """A guard on the service leaves the route open; it has to be a route dependency."""
    from app.routers.edugame import _staff_from_either_carrier

    guarded = [d.dependency for d in (get_game_students.__defaults__ or ())
               if hasattr(d, "dependency")]
    assert _staff_from_either_carrier in guarded


def test_an_empty_course_returns_no_rows_and_a_missing_course_is_refused(db):
    from fastapi import HTTPException

    from app.models.material import MaterialTeacher

    db.add(MaterialTeacher(material_id="EMPTY01", user_id=2))
    db.commit()
    teacher = db.get(User, 2)
    assert get_game_students("EMPTY01", db=db, current_user=teacher) == []

    for bad in ("all", "default", "none", " "):
        with pytest.raises(HTTPException) as caught:
            get_game_students(bad, db=db, current_user=teacher)
        assert caught.value.status_code == 400


def test_a_database_failure_is_503_and_not_a_roster(db, monkeypatch):
    """A failed query used to answer with fourteen invented students."""
    from fastapi import HTTPException

    from app.models.material import MaterialTeacher

    # An administrator skips the course query, so the failure lands inside the handler's try.
    admin = User(user_id=1, name="مسؤول", type_code="ADM")

    def boom(*_a, **_k):
        raise RuntimeError("database is down")

    monkeypatch.setattr(db, "query", boom)
    with pytest.raises(HTTPException) as caught:
        get_game_students("NET01", db=db, current_user=admin)
    assert caught.value.status_code == 503


def test_an_administrator_may_read_any_course(db):
    admin = User(user_id=1, name="مسؤول", type_code="ADM")
    assert [row.name for row in get_game_students("NET01", db=db, current_user=admin)] == ["نور حسن"]


def test_the_endpoint_answers_401_403_and_200_for_the_three_callers(tmp_path, monkeypatch):
    """No session, a session without the role, and a session with it - three answers, and the
    first two are different codes. Driven through the app so the dependency chain is real."""
    from fastapi.testclient import TestClient

    from app.core.security import create_access_token
    from app.db.base import Base as _Base
    from app.main import app

    engine = sa.create_engine(f"sqlite:///{tmp_path/'roster.db'}")
    _Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    session.add_all([
        UserType(code="DR", description="Doctor"), UserType(code="STU", description="Student"),
        User(user_id=2, uni_code="DR002", name="د. سلمى", email="dr2@we.edu.eg",
             password="x", type_code="DR", level=100),
        User(user_id=3, uni_code="10524311", name="نور حسن", email="n1@we.edu.eg",
             password="x", type_code="STU", level=1),
        Material(material_id="NET01", name="شبكات", duration=3),
        MaterialStudent(material_id="NET01", user_id=3),
        User(user_id=9, uni_code="DR009", name="أ. آخر", email="other@we.edu.eg",
             password="x", type_code="DR", level=100),
    ])
    from app.models.material import MaterialTeacher
    session.add(MaterialTeacher(material_id="NET01", user_id=2))
    session.commit()
    session.close()

    import app.db.database as db_module
    monkeypatch.setattr(db_module, "engine", engine, raising=False)
    from app.core.dependencies import get_db as _get_db
    app.dependency_overrides[_get_db] = lambda: sessionmaker(bind=engine)()
    client = TestClient(app)
    try:
        teacher = create_access_token({"sub": "2", "type_code": "DR", "role": "teacher"})
        student = create_access_token({"sub": "3", "type_code": "STU", "role": "student"})
        assert client.get("/api/v1/games/students/NET01").status_code == 401
        assert client.get("/api/v1/games/students/NET01",
                          headers={"Authorization": f"Bearer {student}"}).status_code == 403
        allowed = client.get("/api/v1/games/students/NET01",
                             headers={"Authorization": f"Bearer {teacher}"})
        assert allowed.status_code == 200
        assert [row["name"] for row in allowed.json()] == ["نور حسن"]

        stranger = create_access_token({"sub": "9", "type_code": "DR", "role": "teacher"})
        assert client.get("/api/v1/games/students/NET01",
                          headers={"Authorization": f"Bearer {stranger}"}).status_code == 403

        # The browser session is the cookie, and at this commit the shared guard reads only the
        # Authorization header. A page with no token in storage must still reach its own roster.
        client.cookies.set("admin_token", teacher)
        cookie_only = client.get("/api/v1/games/students/NET01")
        assert cookie_only.status_code == 200, cookie_only.text
        assert [row["name"] for row in cookie_only.json()] == ["نور حسن"]

        # and a course the caller does not teach is still refused with the cookie carrier
        assert client.get("/api/v1/games/students/NET02").status_code == 403
        client.cookies.clear()
    finally:
        app.dependency_overrides.clear()


def test_a_non_staff_account_that_teaches_the_course_is_still_refused(db):
    """Staff is checked on the account row before the course is.

    A student account that still carries a MaterialTeacher row - a downgraded teacher, a
    mistyped import - would pass a course-only check. The guard answers 403 for it, so the
    role decision never depends on the course table alone.
    """
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.core.security import create_access_token
    from app.models.material import MaterialTeacher
    from app.routers.edugame import _staff_from_either_carrier

    db.add(MaterialTeacher(material_id="NET01", user_id=3))
    db.commit()
    token = create_access_token({"sub": "3", "type_code": "STU", "role": "student"})

    with pytest.raises(HTTPException) as caught:
        _staff_from_either_carrier(
            request=SimpleNamespace(cookies={"admin_token": token}),
            credentials=None,
            db=db,
        )
    assert caught.value.status_code == 403


def test_a_student_is_refused_and_a_teacher_passes(db):
    from fastapi import HTTPException

    from app.core.dependencies import require_staff

    with pytest.raises(HTTPException) as caught:
        require_staff(current_user=db.get(User, 3))
    assert caught.value.status_code == 403
    assert require_staff(current_user=db.get(User, 2)).user_id == 2


def test_a_teaching_ta_gets_the_roster_and_an_unrelated_teacher_is_refused(db):
    """Staff is not enough: the teacher has to teach this course."""
    from fastapi import HTTPException

    from app.models.material import MaterialTeacher

    db.add(MaterialTeacher(material_id="NET01", user_id=2))
    db.commit()
    teaching = db.get(User, 2)
    assert [row.name for row in get_game_students("NET01", db=db, current_user=teaching)] == ["نور حسن"]

    stranger = User(user_id=9, name="أ. آخر", type_code="DR")
    with pytest.raises(HTTPException) as caught:
        get_game_students("NET01", db=db, current_user=stranger)
    assert caught.value.status_code == 403


# ── the school-wide board ────────────────────────────────────────────────────────────────────
# GET /api/v1/games/ledger returned the same student rows to anyone, and when it had nothing to
# return it answered with DEFAULT_ROSTER, fourteen invented students with invented points. It is
# staff only now, and a failure is a failure.

def test_the_school_wide_board_is_switched_off(db):
    """410 for a staff caller, and the invented board is not in the module at all."""
    import app.routers.edugame as edugame

    with pytest.raises(HTTPException) as caught:
        edugame.get_game_ledger(
            request=SimpleNamespace(headers={}), response=Response(), db=db,
            current_user=db.get(User, 2),
        )
    assert caught.value.status_code == 410
    assert not hasattr(edugame, "DEFAULT_ROSTER")


def test_the_board_refuses_anonymous_a_student_and_staff_alike(tmp_path, monkeypatch):
    """401 without a credential, 403 without the role, 410 with it - the board is off for all."""
    from fastapi.testclient import TestClient

    from app.core.security import create_access_token
    from app.db.base import Base as _Base
    from app.main import app

    engine = sa.create_engine(f"sqlite:///{tmp_path/'ledger.db'}")
    _Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    session.add_all([
        UserType(code="DR", description="Doctor"), UserType(code="STU", description="Student"),
        User(user_id=2, uni_code="DR002", name="د. سلمى", email="dr2@we.edu.eg",
             password="x", type_code="DR", level=100),
        User(user_id=3, uni_code="10524311", name="نور حسن", email="n1@we.edu.eg",
             password="x", type_code="STU", level=1),
    ])
    session.commit()
    session.close()

    import app.db.database as db_module
    monkeypatch.setattr(db_module, "engine", engine, raising=False)
    from app.core.dependencies import get_db as _get_db
    app.dependency_overrides[_get_db] = lambda: sessionmaker(bind=engine)()
    client = TestClient(app)
    try:
        assert client.get("/api/v1/games/ledger").status_code == 401
        student = create_access_token({"sub": "3", "type_code": "STU", "role": "student"})
        assert client.get("/api/v1/games/ledger",
                          headers={"Authorization": f"Bearer {student}"}).status_code == 403
        teacher = create_access_token({"sub": "2", "type_code": "DR", "role": "teacher"})
        closed = client.get("/api/v1/games/ledger",
                            headers={"Authorization": f"Bearer {teacher}"})
        assert closed.status_code == 410
        assert "ledger" not in closed.json()

        # the browser session, with no token in storage
        client.cookies.set("admin_token", teacher)
        assert client.get("/api/v1/games/ledger").status_code == 410
        client.cookies.clear()
    finally:
        app.dependency_overrides.clear()


def test_a_student_row_carries_no_invented_profile_fields(db):
    """Null stays null. The route used to fill a code, a department and a topic that no row had."""
    from app.models.material import MaterialStudent

    # uni_code is NOT NULL in the model, so the fields that can be absent are department and the
    # topic, which only exists once an attempt carries one.
    orphan = User(user_id=11, uni_code="10524399", name="طالب بلا قسم", email="o@we.edu.eg",
                  password="x", type_code="STU", level=1, department=None)
    db.add(orphan)
    db.add(MaterialStudent(material_id="NET01", user_id=11))
    db.commit()

    rows = get_game_students("NET01", db=db, current_user=db.get(User, 2))
    row = [r for r in rows if r.name == "طالب بلا قسم"][0]
    assert row.uni_code == "10524399"
    assert row.department is None
    assert row.lastTopic is None
    assert (row.totalPoints, row.crowns, row.rounds, row.accSum) == (0, 0, 0, 0)


def test_a_blank_uni_code_renders_blank_and_does_not_break_the_course(db):
    """`"" or None` would turn one blank code into a validation error and a 503 for the course.

    The column is NOT NULL, so a blank string is the only way a code can be missing, and it has
    to render as a blank string rather than be rewritten to null.
    """
    from app.models.material import MaterialStudent

    blank = User(user_id=12, uni_code="", name="طالب بلا كود", email="b@we.edu.eg",
                 password="x", type_code="STU", level=1, department=None)
    db.add(blank)
    db.add(MaterialStudent(material_id="NET01", user_id=12))
    db.commit()

    rows = get_game_students("NET01", db=db, current_user=db.get(User, 2))
    row = [r for r in rows if r.name == "طالب بلا كود"][0]
    assert row.uni_code == ""


def test_the_roster_response_uses_the_published_field_names(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.core.security import create_access_token
    from app.db.base import Base as _Base
    from app.main import app

    engine = sa.create_engine(f"sqlite:///{tmp_path/'fields.db'}")
    _Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    session.add_all([
        UserType(code="DR", description="Doctor"), UserType(code="STU", description="Student"),
        User(user_id=2, uni_code="DR002", name="د. سلمى", email="dr2@we.edu.eg",
             password="x", type_code="DR", level=100),
        User(user_id=3, uni_code="10524311", name="نور حسن", email="n1@we.edu.eg",
             password="x", type_code="STU", level=1),
        Material(material_id="NET01", name="شبكات", duration=3),
        MaterialStudent(material_id="NET01", user_id=3),
    ])
    from app.models.material import MaterialTeacher
    session.add(MaterialTeacher(material_id="NET01", user_id=2))
    session.commit()
    session.close()

    import app.db.database as db_module
    monkeypatch.setattr(db_module, "engine", engine, raising=False)
    from app.core.dependencies import get_db as _get_db
    app.dependency_overrides[_get_db] = lambda: sessionmaker(bind=engine)()
    client = TestClient(app)
    try:
        teacher = create_access_token({"sub": "2", "type_code": "DR", "role": "teacher"})
        rows = client.get("/api/v1/games/students/NET01",
                          headers={"Authorization": f"Bearer {teacher}"}).json()
        assert len(rows) == 1
        assert set(rows[0]) == {"id", "name", "uni_code", "department", "totalPoints",
                               "crowns", "rounds", "accSum", "lastTopic"}
    finally:
        app.dependency_overrides.clear()


def test_the_portal_honor_roll_has_no_invented_list():
    """The teacher portal rendered fourteen invented students whenever the board refused."""
    import os

    path = os.path.join(os.path.dirname(__file__), "..", "app", "routers", "teacher_portal.html")
    with open(path, "r", encoding="utf-8") as f:
        html = f.read()
    assert "C2_HONOR_ROLL_STUDENTS" not in html, "the invented honor roll is still in the page"
    assert html.count("لوحة الشرف متوقفة") == 2, "both closed-board paths must say the board is off"
    assert "لوحة الشرف غير متاحة" not in html, "the old copy must be gone from both paths"
    assert "سجّل الدخول بحساب معلم" not in html, "the copy must not ask a signed-in teacher to sign in"
    assert "credentials: 'same-origin'" in html, "the portal must carry the session it holds"


def test_the_gateway_page_no_longer_loads_the_school_wide_board():
    import os

    path = os.path.join(os.path.dirname(__file__), "..", "app", "routers", "teacher_gateway.html")
    with open(path, "r", encoding="utf-8") as f:
        html = f.read()
    assert 'fetch("/api/v1/games/ledger"' not in html, "the page still copies the school-wide board into the roster"
