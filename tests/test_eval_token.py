import os
import uuid
from datetime import timedelta

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import create_database_engine, get_db
from app.main import app
from app.models import ApiToken, Profile, User
from app.security import token_hash
from app.services.location import location_for_city


load_dotenv()


def _test_engine_or_skip():
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    engine = create_database_engine(database_url)
    with engine.connect() as connection:
        if connection.execute(text("SELECT current_database()")).scalar_one() != "twiggy_test":
            engine.dispose()
            pytest.fail("Expected TEST_DATABASE_URL to point to twiggy_test")
        columns = connection.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'profiles'"
            )
        ).scalars().all()
    required = {"delivery_address", "lat", "lng"}
    if not required.issubset(columns):
        engine.dispose()
        pytest.skip("Run migrate_profile_address.py for the test database first")
    return engine


def test_eval_token_creation_validation_and_authentication():
    engine = _test_engine_or_skip()
    created_user_ids = []

    def override_get_db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            body = {
                "diet": "JAIN",
                "allergens": [" Peanuts "],
                "city": "pUnE",
                "budget": 500,
            }
            first = client.post("/api/eval/token", json=body)
            second = client.post("/api/eval/token", json=body)
            assert first.status_code == 200
            assert second.status_code == 200
            assert set(first.json()) == {"token"}
            assert set(second.json()) == {"token"}

            first_token = first.json()["token"]
            second_token = second.json()["token"]
            assert first_token != second_token

            with Session(engine) as session:
                first_record = session.query(ApiToken).filter_by(
                    token_hash=token_hash(first_token)
                ).one()
                second_record = session.query(ApiToken).filter_by(
                    token_hash=token_hash(second_token)
                ).one()
                assert first_record.kind == "eval"
                assert second_record.kind == "eval"
                assert first_record.expires_at - first_record.created_at == timedelta(days=7)
                assert second_record.expires_at - second_record.created_at == timedelta(days=7)
                assert first_record.token_hash not in {first_token, second_token}
                assert second_record.token_hash not in {first_token, second_token}

                first_user = session.get(User, first_record.user_id)
                second_user = session.get(User, second_record.user_id)
                assert first_user is not None and second_user is not None
                assert first_user.id != second_user.id
                assert first_user.is_eval is True
                assert first_user.password_hash is None
                assert first_user.profile is not None
                assert first_user.profile.diet == "jain"
                assert first_user.profile.allergens == ["peanuts"]
                assert first_user.profile.city == "Pune"
                assert first_user.profile.delivery_address == (
                    "Pune (city-level evaluation location; exact street address not provided)"
                )
                assert first_user.profile.budget == 500
                expected_lat, expected_lng = location_for_city("Pune")
                assert first_user.profile.lat == expected_lat
                assert first_user.profile.lng == expected_lng
                created_user_ids.extend([first_user.id, second_user.id])

            authenticated = client.get(
                "/api/profile",
                headers={"Authorization": f"Bearer {first_token}"},
            )
            assert authenticated.status_code == 200

            invalid_diet = client.post(
                "/api/eval/token",
                json={**body, "diet": "invalid"},
            )
            assert invalid_diet.status_code == 422
            assert any(error["loc"][-1] == "diet" for error in invalid_diet.json()["detail"])

            missing_budget = client.post(
                "/api/eval/token",
                json={key: value for key, value in body.items() if key != "budget"},
            )
            assert missing_budget.status_code == 422
            assert any(error["loc"][-1] == "budget" for error in missing_budget.json()["detail"])
    finally:
        app.dependency_overrides.pop(get_db, None)
        with Session(engine) as session:
            for user_id in created_user_ids:
                session.query(ApiToken).filter_by(user_id=user_id).delete(
                    synchronize_session=False
                )
                session.query(Profile).filter_by(user_id=user_id).delete(
                    synchronize_session=False
                )
                user = session.get(User, user_id)
                if user is not None:
                    session.delete(user)
            session.commit()
        engine.dispose()


def test_normal_signup_requires_non_empty_address():
    engine = _test_engine_or_skip()
    email = f"signup-{uuid.uuid4().hex}@example.com"

    def override_get_db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/auth/signup",
                json={
                    "email": email,
                    "password": "correct-password",
                    "delivery_address": "  42 Residency Road  ",
                },
            )
            assert response.status_code == 201

            profile = client.get(
                "/api/profile",
                headers={"Authorization": f"Bearer {response.json()['token']}"},
            )
            assert profile.status_code == 200
            assert profile.json()["delivery_address"] == "42 Residency Road"

            missing = client.post(
                "/api/auth/signup",
                json={"email": f"missing-{email}", "password": "correct-password"},
            )
            assert missing.status_code == 422
            assert any(
                error["loc"][-1] == "delivery_address"
                for error in missing.json()["detail"]
            )

            null = client.post(
                "/api/auth/signup",
                json={
                    "email": f"null-{email}",
                    "password": "correct-password",
                    "delivery_address": None,
                },
            )
            assert null.status_code == 422
            assert any(
                error["loc"][-1] == "delivery_address"
                for error in null.json()["detail"]
            )

            blank = client.post(
                "/api/auth/signup",
                json={
                    "email": f"blank-{email}",
                    "password": "correct-password",
                    "delivery_address": "   ",
                },
            )
            assert blank.status_code == 422
            assert any(
                error["loc"][-1] == "delivery_address"
                and "must not be blank" in error["msg"]
                for error in blank.json()["detail"]
            )
    finally:
        app.dependency_overrides.pop(get_db, None)
        with Session(engine) as session:
            user = session.query(User).filter_by(email=email).one_or_none()
            if user is not None:
                session.query(ApiToken).filter_by(user_id=user.id).delete(
                    synchronize_session=False
                )
                session.query(Profile).filter_by(user_id=user.id).delete(
                    synchronize_session=False
                )
                session.delete(user)
                session.commit()
        engine.dispose()
