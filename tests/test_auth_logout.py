import os
import uuid

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import create_database_engine, get_db
from app.main import app
from app.models import ApiToken, Profile, User


load_dotenv()


@pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"),
    reason="TEST_DATABASE_URL is not configured",
)
def test_logout_returns_204_and_revokes_bearer_token():
    database_url = os.environ["TEST_DATABASE_URL"]
    engine = create_database_engine(database_url)
    email = f"logout-{uuid.uuid4().hex}@example.com"

    with engine.connect() as connection:
        if connection.execute(text("SELECT current_database()")).scalar_one() != "twiggy_test":
            engine.dispose()
            pytest.fail("Expected TEST_DATABASE_URL to point to twiggy_test")
        profile_columns = connection.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'profiles' AND column_name IN "
                "('delivery_address', 'lat', 'lng')"
            )
        ).all()
    if len(profile_columns) != 3:
        engine.dispose()
        pytest.skip("Run migrate_profile_address.py for the test database first")

    def override_get_db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            signup = client.post(
                "/api/auth/signup",
                json={
                    "email": email,
                    "password": "correct-password",
                    "delivery_address": "1 Test Street",
                },
            )
            assert signup.status_code == 201
            token = signup.json()["token"]

            logout = client.post(
                "/api/auth/logout",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert logout.status_code == 204
            assert logout.content == b""

            profile = client.get(
                "/api/profile",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert profile.status_code == 401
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
