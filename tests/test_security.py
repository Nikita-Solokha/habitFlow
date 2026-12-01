import pytest
from app import create_app, db, User

@pytest.fixture()
def client(tmp_path):
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "qa-test-secret",
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'qa.db'}",
        "WTF_CSRF_ENABLED": False,
    })
    with app.app_context():
        db.create_all()
    with app.test_client() as client:
        yield client
    with app.app_context():
        db.drop_all()

def signup(client, username, email):
    return client.post("/register", data={
        "username": username, "email": email, "password": "test-password-123"
    })

def test_private_dashboard_requires_authentication(client):
    response = client.get("/dashboard")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]

def test_duplicate_username_is_case_insensitive(client):
    signup(client, "HabitUser", "first@example.com")
    response = signup(client, "habituser", "second@example.com")
    assert response.status_code == 200
    with client.application.app_context():
        assert User.query.count() == 1
