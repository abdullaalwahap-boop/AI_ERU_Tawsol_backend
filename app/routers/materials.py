from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.core.dependencies import get_current_user
from app.core.security import get_current_user_id, require_admin_role
from app.models.user import User
from app.routers.edugame import _require_course_access, _staff_from_either_carrier
from app.schemas.material import (
    MaterialOut,
    MaterialCreate,
    MaterialUpdate,
    EnrollStudentIn,
    AssignTeacherIn,
    EnrollmentOut,
)
from app.services import material_service as svc

router = APIRouter(tags=["Materials"])


@router.get("", response_model=list[MaterialOut])
@router.get("/", response_model=list[MaterialOut])
def list_materials(db: Session = Depends(get_db)):
    """Return all available courses / materials."""
    return svc.get_all_materials(db)


@router.post("", response_model=MaterialOut, status_code=status.HTTP_201_CREATED)
@router.post("/", response_model=MaterialOut, status_code=status.HTTP_201_CREATED)
def create_material(
    data: MaterialCreate,
    db: Session = Depends(get_db),
    admin_id: int = Depends(require_admin_role),
):
    """Add a new course / material (Admin only)."""
    return svc.create_material(db, data)


_optional_bearer = HTTPBearer(auto_error=False)


def _current_user_from_either_carrier(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_optional_bearer),
    db: Session = Depends(get_db),
) -> User:
    """The signed-in account, from the bearer token or from the session cookie.

    Same two carriers and the same validation the arena roster guard uses; only the role test is
    left to the caller, because a student is allowed to read their own course list.
    """
    token = None
    if credentials and credentials.credentials:
        token = credentials.credentials
    if not token:
        token = request.cookies.get("admin_token")
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_id = get_current_user_id(
        HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    )
    return get_current_user(user_id=user_id, db=db)


def _require_self_or_staff(user_id: int, current_user: User) -> None:
    """A student reads only their own courses; a doctor, TA or admin reads any."""
    if current_user.user_id == user_id or current_user.type_code in ("DR", "TA", "ADM"):
        return
    raise HTTPException(status_code=403, detail="لا يمكن عرض مقررات حساب آخر.")


@router.get("/student/{user_id}", response_model=list[MaterialOut])
def student_materials(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(_current_user_from_either_carrier),
):
    """Return courses for a student.

    The route carried no dependency, so a request with no credential at all could read any
    student's course list by user id. The caller must now be that student, or staff.
    """
    _require_self_or_staff(user_id, current_user)
    return svc.get_student_materials(db, user_id)


@router.get("/teacher/{user_id}", response_model=list[MaterialOut])
def teacher_materials(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(_current_user_from_either_carrier),
):
    """Return courses taught by a doctor/teacher.

    Same gap as the student route: no dependency, so any caller could read any teacher's
    assignments by user id. The caller must now be that teacher, or staff.
    """
    _require_self_or_staff(user_id, current_user)
    return svc.get_teacher_materials(db, user_id)


@router.get("/{material_id}/students")
def get_material_students(
    material_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(_staff_from_either_carrier),
):
    """Return enrolled students for a specific course/material.

    Staff **and** the course, the same rule the arena roster applies. This route is mounted at
    both /materials and /courses, so both spellings were open: a request with no credential read
    a course roster, and an unknown course id fell through to the first forty student accounts.
    """
    _require_course_access(db, material_id, current_user)
    return svc.get_material_students(db, material_id)


@router.get("/{material_id}", response_model=MaterialOut)
def get_material(material_id: str, db: Session = Depends(get_db)):
    """Get single course details."""
    return svc.get_material_by_id(db, material_id)


@router.put("/{material_id}", response_model=MaterialOut)
def update_material(
    material_id: str,
    data: MaterialUpdate,
    db: Session = Depends(get_db),
    admin_id: int = Depends(require_admin_role),
):
    """Update a course (Admin only)."""
    return svc.update_material(db, material_id, data)


@router.delete("/{material_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_material(
    material_id: str,
    db: Session = Depends(get_db),
    admin_id: int = Depends(require_admin_role),
):
    """Delete a course (Admin only)."""
    svc.delete_material(db, material_id)
    return None


@router.post("/enroll", response_model=EnrollmentOut)
def enroll_student(
    data: EnrollStudentIn,
    db: Session = Depends(get_db),
    admin_id: int = Depends(require_admin_role),
):
    """Enroll a student in a course (Admin only)."""
    return svc.enroll_student(db, data)


@router.post("/assign-teacher", response_model=EnrollmentOut)
def assign_teacher(
    data: AssignTeacherIn,
    db: Session = Depends(get_db),
    admin_id: int = Depends(require_admin_role),
):
    """Assign a doctor/teacher to a course (Admin only)."""
    return svc.assign_teacher(db, data)
