from datetime import datetime, timezone
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from starlette.websockets import WebSocketDisconnect

from main import app
from models import models
from routers import marketplace


def _register_recruiter(
    client: TestClient,
    email: str,
    name: str = "Recruiter",
    company_name: str | None = None,
) -> dict:
    payload = {
        "name": name,
        "title": "Hiring Lead",
        "email": email,
        "password": "password123",
    }
    if company_name is not None:
        payload["company_name"] = company_name
    resp = client.post("/api/v1/recruiters/register", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _register_student(client: TestClient, email: str, username: str) -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "password123",
            "username": username,
            "display_name": f"Student {username}",
            "major": "Computer Science",
            "student_year": 3,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_job(client: TestClient, token: str, title: str, skills: list[str] | None = None) -> dict:
    payload = {
        "title": title,
        "company": "Nam Studio",
        "salary": "4-6 triệu ₫/tháng",
        "location": "Đà Nẵng",
        "description": "Build accessible student recruitment interfaces and tests.",
        "gpa": "3.0",
        "languages": "IELTS 6.0",
        "other_reqs": "3 sessions per week",
    }
    if skills is not None:
        payload["skills"] = skills
    resp = client.post("/api/v1/jobs", json=payload, headers=_auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()["job"]


def test_recruiter_ownership_isolation_and_counts(client: TestClient):
    rec_a = _register_recruiter(client, "rec_a@example.com", "Rec A", company_name="Nam Studio")
    rec_b = _register_recruiter(client, "rec_b@example.com", "Rec B", company_name="Other Co")
    student = _register_student(client, "stu1@example.com", "stu1")

    job_with_app = _create_job(client, rec_a["access_token"], "Frontend Intern", ["React", "TypeScript"])
    job_empty = _create_job(client, rec_a["access_token"], "Backend Intern", ["FastAPI"])
    _create_job(client, rec_b["access_token"], "Rec B Vacancy", ["Go"])

    apply_resp = client.post(
        f"/api/v1/jobs/{job_with_app['id']}/apply",
        json={"display_name": "Student One", "major": "CS", "student_year": 3},
        headers=_auth(student["access_token"]),
    )
    assert apply_resp.status_code == 201
    app_id = apply_resp.json()["application_id"]

    # Recruiter A sees both own jobs (including zero-application job) with accurate counts.
    jobs_a = client.get("/api/v1/recruiter/jobs", headers=_auth(rec_a["access_token"]))
    assert jobs_a.status_code == 200
    by_id = {j["id"]: j for j in jobs_a.json()}
    assert set(by_id.keys()) == {job_with_app["id"], job_empty["id"]}
    assert by_id[job_with_app["id"]]["total_applications"] == 1
    assert by_id[job_with_app["id"]]["new_applications"] == 1
    assert by_id[job_with_app["id"]]["interview_count"] == 0
    assert by_id[job_empty["id"]]["total_applications"] == 0

    # Recruiter B cannot see or mutate Recruiter A's job or application.
    jobs_b = client.get("/api/v1/recruiter/jobs", headers=_auth(rec_b["access_token"]))
    assert jobs_b.status_code == 200
    assert job_with_app["id"] not in {j["id"] for j in jobs_b.json()}

    assert client.get(
        f"/api/v1/recruiter/jobs/{job_with_app['id']}",
        headers=_auth(rec_b["access_token"]),
    ).status_code == 403
    assert client.put(
        f"/api/v1/jobs/{job_with_app['id']}",
        json={
            "title": "Hijacked",
            "company": "Other Co",
            "salary": "1M",
            "location": "HN",
            "description": "Unauthorized edit attempt here",
        },
        headers=_auth(rec_b["access_token"]),
    ).status_code == 403
    assert client.patch(
        f"/api/v1/jobs/{job_with_app['id']}/status",
        json={"status": "closed"},
        headers=_auth(rec_b["access_token"]),
    ).status_code == 403
    assert client.delete(
        f"/api/v1/jobs/{job_with_app['id']}",
        headers=_auth(rec_b["access_token"]),
    ).status_code == 403
    assert client.get(
        f"/api/v1/recruiter/applications?job_id={job_with_app['id']}",
        headers=_auth(rec_b["access_token"]),
    ).status_code == 403
    assert client.get(
        f"/api/v1/recruiter/applications/{app_id}",
        headers=_auth(rec_b["access_token"]),
    ).status_code == 403
    assert client.patch(
        f"/api/v1/applications/{app_id}/status",
        json={"status": "interview"},
        headers=_auth(rec_b["access_token"]),
    ).status_code == 403

    # Recruiter A moves application to interview and sees updated counts.
    assert client.patch(
        f"/api/v1/applications/{app_id}/status",
        json={"status": "interview"},
        headers=_auth(rec_a["access_token"]),
    ).status_code == 200
    detail_job = client.get(
        f"/api/v1/recruiter/jobs/{job_with_app['id']}",
        headers=_auth(rec_a["access_token"]),
    ).json()
    assert detail_job["total_applications"] == 1
    assert detail_job["new_applications"] == 0
    assert detail_job["interview_count"] == 1


def test_cv_visibility_and_no_telemetry_leakage(client: TestClient, db_session_factory):
    rec = _register_recruiter(client, "rec_cv@example.com")
    student = _register_student(client, "stu_cv@example.com", "stucv")

    # Seed private StudentContext telemetry; it must never leak into GET /api/v1/cvs.
    with db_session_factory() as db:
        db.add(
            models.StudentContext(
                id=uuid.uuid4(),
                student_id=uuid.UUID(student["student_id"]),
                raw_input={"student_info": {"gpa": 3.8, "skills": ["Rust", "C++"]}},
                ai_plan={"student_summary": "Private academic plan"},
                ai_status="COMPLETED",
                updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )
        db.commit()

    # Unauthenticated and student requests to GET /api/v1/cvs are rejected.
    assert client.get("/api/v1/cvs").status_code in (401, 403)
    assert client.get("/api/v1/cvs", headers=_auth(student["access_token"])).status_code == 401

    # Recruiter sees empty list when student only has telemetry.
    assert client.get("/api/v1/cvs", headers=_auth(rec["access_token"])).json() == []

    # Saving a CV without is_published keeps it private.
    save_resp = client.post(
        "/api/v1/cvs",
        json={
            "name": "Nguyen Minh Anh",
            "major": "CS",
            "university": "VKU",
            "gpa": 3.52,
            "skills": "React, TypeScript",
            "projects": "Built a room-booking web app.",
        },
        headers=_auth(student["access_token"]),
    )
    assert save_resp.status_code == 201
    assert save_resp.json()["cv"]["is_published"] is False
    assert client.get("/api/v1/cvs", headers=_auth(rec["access_token"])).json() == []

    # Explicitly publishing exposes it to recruiters with projects.
    pub_resp = client.post(
        "/api/v1/cvs",
        json={
            "name": "Nguyen Minh Anh",
            "major": "CS",
            "university": "VKU",
            "gpa": 3.52,
            "skills": "React, TypeScript",
            "is_published": True,
        },
        headers=_auth(student["access_token"]),
    )
    assert pub_resp.status_code == 201
    cvs = client.get("/api/v1/cvs", headers=_auth(rec["access_token"])).json()
    assert len(cvs) == 1
    assert cvs[0]["projects"] == "Built a room-booking web app."
    assert cvs[0]["is_published"] is True


def test_startup_seeding_is_opt_in_and_uses_test_database(db_session_factory, monkeypatch):
    with TestClient(app), db_session_factory() as db:
        assert db.query(models.Job).count() == 0
    monkeypatch.setenv("SEED_DEMO_JOBS", "true")
    with TestClient(app), db_session_factory() as db:
        assert db.query(models.Job).count() == len(marketplace.SEED_JOBS)


@pytest.mark.parametrize("orphan", [False, True])
def test_matching_email_does_not_grant_cv_ownership(client: TestClient, db_session_factory, orphan):
    student = _register_student(client, "current@example.com", "current")
    headers = _auth(student["access_token"])
    owner = _register_student(client, "former@example.com", "former")
    owner_id = None if orphan else uuid.UUID(owner["student_id"])
    with db_session_factory() as db:
        db.add(models.StudentCV(student_id=owner_id, email=student["email"], name="Private CV"))
        db.commit()

    assert client.get("/api/v1/cvs/me", headers=headers).status_code == 404
    assert client.post("/api/v1/cvs", headers=headers, json={"name": "Changed"}).status_code == 409
    recruiter = _register_recruiter(client, "rec@example.com")
    job = _create_job(client, recruiter["access_token"], "CV ownership")
    response = client.post(f"/api/v1/jobs/{job['id']}/apply", headers=headers, json={"attach_cv": True})
    assert response.status_code == 400
    with db_session_factory() as db:
        cv = db.query(models.StudentCV).one()
        assert (cv.student_id, cv.name) == (owner_id, "Private CV")
        assert db.query(models.JobApplication).count() == 0


def test_application_cv_snapshots_and_idempotency(client: TestClient, db_session_factory):
    rec = _register_recruiter(client, "rec_snap@example.com")
    student = _register_student(client, "stu_snap@example.com", "stusnap")
    job_plain = _create_job(client, rec["access_token"], "No CV Job", ["React"])
    job_cv = _create_job(client, rec["access_token"], "With CV Job", ["React", "TypeScript"])

    # Applying with attach_cv=True before saving a CV fails explicitly.
    fail_apply = client.post(
        f"/api/v1/jobs/{job_cv['id']}/apply",
        json={"attach_cv": True},
        headers=_auth(student["access_token"]),
    )
    assert fail_apply.status_code == 400

    # Student saves a PRIVATE CV.
    client.post(
        "/api/v1/cvs",
        json={
            "name": "Tran Gia Huy",
            "major": "CS",
            "university": "VKU",
            "gpa": 3.4,
            "skills": "React, TypeScript",
            "projects": "Original project v1",
            "is_published": False,
        },
        headers=_auth(student["access_token"]),
    )

    # 1. Legacy apply without CV does NOT attach the student's private CV.
    plain_resp = client.post(
        f"/api/v1/jobs/{job_plain['id']}/apply",
        json={"display_name": "Tran Gia Huy", "major": "CS", "student_year": 3},
        headers=_auth(student["access_token"]),
    )
    assert plain_resp.status_code == 201
    plain_detail = client.get(
        f"/api/v1/recruiter/applications/{plain_resp.json()['application_id']}?job_id={job_plain['id']}",
        headers=_auth(rec["access_token"]),
    ).json()
    assert plain_detail["has_cv_snapshot"] is False
    assert plain_detail["cv_snapshot"] is None
    assert plain_detail["cv_submitted_at"] is None
    with db_session_factory() as db:
        assert db.scalar(
            text("SELECT cv_snapshot IS NULL FROM job_applications WHERE id = :id"),
            {"id": plain_resp.json()["application_id"]},
        )

    # 2. Apply with attach_cv=True freezes a snapshot even when CV is private.
    snap_resp = client.post(
        f"/api/v1/jobs/{job_cv['id']}/apply",
        json={"display_name": "Tran Gia Huy", "attach_cv": True},
        headers=_auth(student["access_token"]),
    )
    assert snap_resp.status_code == 201
    app_id = snap_resp.json()["application_id"]

    # Student edits their CV later; the submitted snapshot stays frozen.
    client.post(
        "/api/v1/cvs",
        json={
            "name": "Tran Gia Huy",
            "major": "CS",
            "university": "VKU",
            "gpa": 3.9,
            "skills": "Rust",
            "projects": "Edited project v2",
        },
        headers=_auth(student["access_token"]),
    )

    # Recruiter updates status to interview.
    client.patch(
        f"/api/v1/applications/{app_id}/status",
        json={"status": "interview"},
        headers=_auth(rec["access_token"]),
    )
    before_dup = client.get(
        f"/api/v1/recruiter/applications/{app_id}",
        headers=_auth(rec["access_token"]),
    ).json()
    assert before_dup["cv_snapshot"]["projects"] == "Original project v1"
    assert before_dup["application_status"] == "interview"

    # 3. Duplicate submission is idempotent: does not overwrite snapshot, applied_at, or status.
    dup_resp = client.post(
        f"/api/v1/jobs/{job_cv['id']}/apply",
        json={"display_name": "Changed Name", "attach_cv": True},
        headers=_auth(student["access_token"]),
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["already_applied"] is True
    assert dup_resp.json()["application_id"] == app_id

    after_dup = client.get(
        f"/api/v1/recruiter/applications/{app_id}",
        headers=_auth(rec["access_token"]),
    ).json()
    assert after_dup["applied_at"] == before_dup["applied_at"]
    assert after_dup["application_status"] == "interview"
    assert after_dup["cv_snapshot"] == before_dup["cv_snapshot"]


def test_backwards_compatibility_and_field_preservation(client: TestClient):
    rec = _register_recruiter(client, "rec_compat@example.com", company_name="Nam Studio")
    student = _register_student(client, "stu_compat@example.com", "stucompat")

    # PUT /recruiters/me omitting company fields preserves company_name.
    update_rec = client.put(
        "/api/v1/recruiters/me",
        json={"name": "Rec Updated", "title": "Lead", "bio": "Bio", "skills": ""},
        headers=_auth(rec["access_token"]),
    )
    assert update_rec.status_code == 200
    assert update_rec.json()["user"]["company_name"] == "Nam Studio"

    # PUT /jobs/{id} omitting skills preserves existing skills; sending skills=[] clears them.
    job = _create_job(client, rec["access_token"], "Compat Job", ["React", "TypeScript", "react"])
    assert job["skills"] == ["React", "TypeScript"]
    headers = _auth(rec["access_token"])
    path = f"/api/v1/jobs/{job['id']}"
    assert client.put(path, headers=headers, json={**job, "logo": "legacy-logo"}).status_code == 200

    legacy_put = client.put(
        f"/api/v1/jobs/{job['id']}",
        json={
            "title": "Compat Job Edited",
            "company": "Nam Studio",
            "salary": "5M",
            "location": "Da Nang",
            "description": "Updated description from legacy client without skills key",
        },
        headers=_auth(rec["access_token"]),
    )
    assert legacy_put.status_code == 200
    assert legacy_put.json()["job"]["skills"] == ["React", "TypeScript"]
    assert legacy_put.json()["job"]["logo"] == "legacy-logo"

    clear_put = client.put(
        f"/api/v1/jobs/{job['id']}",
        json={
            "title": "Compat Job Cleared",
            "company": "Nam Studio",
            "salary": "5M",
            "location": "Da Nang",
            "description": "Updated description explicitly clearing skills",
            "skills": [],
            "logo": "",
        },
        headers=_auth(rec["access_token"]),
    )
    assert clear_put.status_code == 200
    assert clear_put.json()["job"]["skills"] == []
    assert clear_put.json()["job"]["logo"] == ""

    # GET /applications/me continues returning list[int].
    client.post(f"/api/v1/jobs/{job['id']}/apply", headers=_auth(student["access_token"]))
    my_apps = client.get("/api/v1/applications/me", headers=_auth(student["access_token"]))
    assert my_apps.status_code == 200
    assert my_apps.json() == [job["id"]]

    # POST /cvs omitting projects & is_published preserves both existing values.
    client.post(
        "/api/v1/cvs",
        json={
            "name": "Compat Student",
            "projects": "Keep this project",
            "is_published": True,
        },
        headers=_auth(student["access_token"]),
    )
    legacy_cv = client.post(
        "/api/v1/cvs",
        json={"name": "Compat Student Renamed"},
        headers=_auth(student["access_token"]),
    )
    assert legacy_cv.status_code == 201
    assert legacy_cv.json()["cv"]["projects"] == "Keep this project"
    assert legacy_cv.json()["cv"]["is_published"] is True


def test_websocket_authentication_and_targeted_delivery(client: TestClient):
    rec_a = _register_recruiter(client, "ws_rec_a@example.com")
    rec_b = _register_recruiter(client, "ws_rec_b@example.com")
    student = _register_student(client, "ws_stu@example.com", "wsstu")
    job = _create_job(client, rec_a["access_token"], "WS Target Job", ["Python"])

    # Unauthenticated and email-spoofed WebSocket connections are rejected.
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws"):
            pass
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws?email=ws_rec_a@example.com"):
            pass

    with (
        client.websocket_connect(f"/ws?token={rec_a['access_token']}") as ws_rec_a,
        client.websocket_connect(f"/ws?token={rec_b['access_token']}") as ws_rec_b,
        client.websocket_connect(f"/ws?token={student['access_token']}") as ws_student,
    ):
        # Applying notifies ONLY recruiter A, never recruiter B.
        apply_resp = client.post(
            f"/api/v1/jobs/{job['id']}/apply",
            json={"display_name": "WS Student"},
            headers=_auth(student["access_token"]),
        )
        assert apply_resp.status_code == 201
        app_id = apply_resp.json()["application_id"]

        notif = ws_rec_a.receive_json()
        assert notif["type"] == "notification"
        assert notif["application_id"] == app_id

        # Recruiter B receives nothing (ping/pong arrives immediately with no prior event).
        ws_rec_b.send_json({"type": "ping"})
        assert ws_rec_b.receive_json() == {"type": "pong"}

        # Status update notifies ONLY the applicant student, never recruiter B.
        client.patch(
            f"/api/v1/applications/{app_id}/status",
            json={"status": "interview"},
            headers=_auth(rec_a["access_token"]),
        )
        status_event = ws_student.receive_json()
        assert status_event["type"] == "status_update"
        assert status_event["status"] == "interview"

        ws_rec_b.send_json({"type": "ping"})
        assert ws_rec_b.receive_json() == {"type": "pong"}

        # CV upsert emits no broadcast to anyone.
        client.post(
            "/api/v1/cvs",
            json={"name": "WS Student", "is_published": True},
            headers=_auth(student["access_token"]),
        )
        ws_rec_a.send_json({"type": "ping"})
        assert ws_rec_a.receive_json() == {"type": "pong"}
