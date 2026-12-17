"""The course roster and the per-user course lists are no longer open reads.

At the deployed source `GET /materials/{id}/students` carried no dependency, and the router is
mounted at both /materials and /courses, so both spellings answered a request with no credential
at all with a list of student rows. An unknown course id did not come back empty either: the
service fell through to the first forty student accounts, so a made-up id returned a class of
unrelated students. `GET /materials/student/{id}` and `/materials/teacher/{id}` were open the
same way, and `GET /quiz/session/{id}/all-answers` reached its session lookup with no guard.
"""

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

from fastapi import HTTPException

from app.db.base import Base
from app.models.material import Material, MaterialStudent, MaterialTeacher
from app.models.user import User, UserType
from app.routers import materials as materials_router
from app.routers import quiz as quiz_router
from app.routers.edugame import _staff_from_either_carrier
from app.services import material_service as svc


@pytest.fixture()
def db():
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    session.add_all([
        UserType(code="DR", description="Doctor"),
        UserType(code="STU", description="Student"),
        UserType(code="ADM", description="Administrator"),
        User(user_id=1, uni_code="ADM001", name="مشرف", email="adm@we.edu.eg",
             password="x", type_code="ADM", level=100),
        User(user_id=2, uni_code="DR002", name="د. سلمى", email="dr2@we.edu.eg",
             password="x", type_code="DR", level=100),
        User(user_id=3, uni_code="10524311", name="نور حسن", email="n1@we.edu.eg",
             password="x", type_code="STU", level=1),
        User(user_id=4, uni_code="10524312", name="سارة عمر", email="s2@we.edu.eg",
             password="x", type_code="STU", level=1),
        Material(material_id="NET01", name="شبكات", duration=3),
        MaterialStudent(material_id="NET01", user_id=3),
        MaterialTeacher(material_id="NET01", user_id=2),
    ])
    session.commit()
    yield session
    session.close()


def _route(name):
    """Look the handler up on the router so a missing guard fails its own test, not collection."""
    handler = getattr(materials_router, name, None)
    assert handler is not None, f"{name} is missing"
    return handler


def _deps(func):
    return [d.dependency for d in (func.__defaults__ or ()) if hasattr(d, "dependency")]


def test_the_roster_route_carries_a_staff_guard():
    """A guard in the service leaves the route open; it has to be a route dependency."""
    assert _staff_from_either_carrier in _deps(_route("get_material_students"))


def test_both_mount_points_reach_the_guarded_route():
    """/materials and /courses are the same router, so both spellings were open."""
    paths = [r.path for r in materials_router.router.routes]
    assert "/{material_id}/students" in paths
    main_source = open("app/main.py").read()
    assert 'include_router(materials.router, prefix="/materials")' in main_source
    assert 'include_router(materials.router, prefix="/courses")' in main_source


def test_an_unknown_course_returns_no_rows(db):
    """The first-forty-students fallback is gone: a made-up id answers with an empty list."""
    assert svc.get_material_students(db, "999999") == []


def test_an_empty_course_returns_no_rows(db):
    db.add(Material(material_id="EMPTY01", name="فارغ", duration=1))
    db.commit()
    assert svc.get_material_students(db, "EMPTY01") == []


def test_a_staff_member_who_does_not_teach_the_course_is_refused(db):
    from app.routers.edugame import _require_course_access
    other = User(user_id=9, uni_code="DR009", name="أ. آخر", email="o@we.edu.eg",
                 password="x", type_code="DR", level=100)
    with pytest.raises(HTTPException) as err:
        _require_course_access(db, "NET01", other)
    assert err.value.status_code == 403


def test_the_assigned_teacher_reads_their_own_roster(db):
    teacher = db.query(User).filter(User.user_id == 2).first()
    rows = _route("get_material_students")("NET01", db, teacher)
    assert [r["user_id"] for r in rows] == [3]


def test_an_admin_reads_any_roster(db):
    admin = db.query(User).filter(User.user_id == 1).first()
    rows = _route("get_material_students")("NET01", db, admin)
    assert [r["user_id"] for r in rows] == [3]


def test_the_course_list_routes_carry_an_authentication_guard():
    guard = _route("_current_user_from_either_carrier")
    assert guard in _deps(_route("student_materials"))
    assert guard in _deps(_route("teacher_materials"))


def test_a_student_reads_only_their_own_courses():
    student = User(user_id=3, uni_code="10524311", name="نور", email="n@we.edu.eg",
                   password="x", type_code="STU", level=1)
    _route("_require_self_or_staff")(3, student)  # own list is allowed
    with pytest.raises(HTTPException) as err:
        _route("_require_self_or_staff")(4, student)
    assert err.value.status_code == 403


def test_a_teacher_may_read_a_students_courses():
    teacher = User(user_id=2, uni_code="DR002", name="د. سلمى", email="d@we.edu.eg",
                   password="x", type_code="DR", level=100)
    _route("_require_self_or_staff")(3, teacher)


def test_all_answers_is_staff_only():
    assert _staff_from_either_carrier in _deps(getattr(quiz_router, "get_all_session_answers"))
