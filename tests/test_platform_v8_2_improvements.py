"""Verification tests for Q-WSM v8.2 Platform Improvements:
1. API latency telemetry middleware (X-Process-Time-Ms) & /admin/api/telemetry RBAC.
2. Egress-optimized ETag / 304 Not Modified on /api/v1/games/ledger.
3. Offline-resilient check-in queue & dashboard telemetry KPI card presence.
"""

from fastapi.testclient import TestClient

from app.main import app
from app.core.security import create_access_token


def test_telemetry_header_and_admin_endpoint():
    client = TestClient(app)

    # Unauthenticated request rejected 401/403 on /admin/api/telemetry
    r_unauth = client.get("/admin/api/telemetry")
    assert r_unauth.status_code in (401, 403)
    assert "X-Process-Time-Ms" in r_unauth.headers

    # Student rejected 403
    stu_hdr = {"Authorization": f"Bearer {create_access_token({'sub': '3', 'type': 'STU'})}"}
    r_stu = client.get("/admin/api/telemetry", headers=stu_hdr)
    assert r_stu.status_code == 403

    # Admin receives telemetry summary
    adm_hdr = {"Authorization": f"Bearer {create_access_token({'sub': '1', 'type': 'ADM'})}"}
    r_adm = client.get("/admin/api/telemetry", headers=adm_hdr)
    assert r_adm.status_code == 200
    body = r_adm.json()
    assert body["total_requests"] >= 1
    assert "p95_ms" in body and "avg_ms" in body and "error_rate_pct" in body


def test_ledger_etag_304_not_modified(tmp_path):
    """The board's ETag behaviour, on a seeded database and as a staff caller.

    This test used to run against an unseeded database and pass, because a failed query answered
    with DEFAULT_ROSTER. With that stand-in gone the route needs a real account and a real table,
    so the test brings both.
    """
    import sqlalchemy as sa
    from sqlalchemy.orm import sessionmaker

    from app.core.dependencies import get_db as _get_db
    from app.db.base import Base
    from app.models.user import User, UserType

    engine = sa.create_engine(f"sqlite:///{tmp_path/'etag.db'}")
    Base.metadata.create_all(bind=engine)
    seed = sessionmaker(bind=engine)()
    seed.add_all([
        UserType(code="TA", description="Teaching assistant"),
        UserType(code="STU", description="Student"),
        User(user_id=2, uni_code="TA002", name="م. هدى", email="ta2@we.edu.eg",
             password="x", type_code="TA", level=100),
    ])
    seed.commit()
    seed.close()
    app.dependency_overrides[_get_db] = lambda: sessionmaker(bind=engine)()

    client = TestClient(app)
    staff = {"Authorization": f"Bearer {create_access_token({'sub': '2', 'type_code': 'TA', 'role': 'teacher'})}"}
    r1 = client.get("/api/v1/games/ledger", headers=staff)
    assert r1.status_code == 200
    etag = r1.headers.get("ETag")
    assert etag

    r2 = client.get("/api/v1/games/ledger", headers={**staff, "If-None-Match": etag})
    assert r2.status_code == 304


def test_html_v8_2_features_present():
    client = TestClient(app)
    chk = client.get("/checkin")
    assert chk.status_code == 200
    assert "flushOfflineCheckinQueue" in chk.text
    assert "we_offline_checkin_queue" in chk.text

    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert "telemetry-kpi-card" in dash.text
    assert "/admin/api/telemetry" in dash.text
