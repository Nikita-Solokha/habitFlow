import pytest
from app import create_app, db, User, Habit, HabitLog
from datetime import date

@pytest.fixture()
def client(tmp_path):
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-secret",
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
        "WTF_CSRF_ENABLED": False,
    })
    with app.app_context():
        db.create_all()
    with app.test_client() as client:
        yield client
    with app.app_context():
        db.drop_all()

def register_and_login(client, username="tester", email="tester@example.com"):
    client.post("/register", data={"username": username, "email": email, "password": "correct-horse-battery"})
    return client.post("/login", data={"username": username, "password": "correct-horse-battery"})

def test_register_login_and_dashboard(client):
    response = register_and_login(client)
    assert response.status_code == 302
    assert client.get("/dashboard").status_code == 200

def test_user_can_create_and_toggle_habit(client):
    register_and_login(client)
    response = client.post("/habits/new", data={"name": "Read", "description": "10 pages", "target_daily": "y"})
    assert response.status_code == 302
    with client.application.app_context():
        habit = Habit.query.first()
        assert habit.name == "Read"
        hid = habit.id
    client.post(f"/habits/{hid}/toggle")
    with client.application.app_context():
        log = HabitLog.query.filter_by(habit_id=hid, log_date=date.today()).first()
        assert log is not None and log.completed is True

def test_user_cannot_edit_another_users_habit(client):
    register_and_login(client)
    with client.application.app_context():
        user = User.query.filter_by(username="tester").first()
        habit = Habit(name="Private", user_id=user.id)
        db.session.add(habit)
        db.session.commit()
        hid = habit.id
    client.post("/logout")
    register_and_login(client, "second", "second@example.com")
    assert client.get(f"/habits/{hid}/edit").status_code == 403

def test_health_endpoint(client):
    assert client.get("/health").json == {"status": "ok"}


def test_calendar_can_toggle_past_day_and_stats_show_streak(client):
    register_and_login(client)
    client.post("/habits/new", data={"name": "Walk", "description": "Daily walk", "target_daily": "y"})
    with client.application.app_context():
        habit = Habit.query.first()
        hid = habit.id
    past_day = date.today().replace(day=1)
    response = client.post(f"/habits/{hid}/calendar-toggle", data={"log_date": past_day.isoformat()})
    assert response.status_code == 302
    with client.application.app_context():
        log = HabitLog.query.filter_by(habit_id=hid, log_date=past_day).first()
        assert log is not None and log.completed is True
    stats_response = client.get("/stats")
    assert stats_response.status_code == 200
    assert "Календарь активности" in stats_response.get_data(as_text=True)


def test_user_can_save_daily_note_and_export_csv(client):
    register_and_login(client)
    client.post("/habits/new", data={"name": "Read", "description": "Books", "target_daily": "y"})
    with client.application.app_context():
        habit = Habit.query.first()
        hid = habit.id
    response = client.post(f"/habits/{hid}/note", data={"notes": "Прочитал 20 страниц"})
    assert response.status_code == 302
    with client.application.app_context():
        log = HabitLog.query.filter_by(habit_id=hid, log_date=date.today()).first()
        assert log.notes == "Прочитал 20 страниц"
    dashboard = client.get("/dashboard")
    assert "Прочитал 20 страниц" in dashboard.get_data(as_text=True)
    exported = client.get("/stats/export.csv")
    assert exported.status_code == 200
    assert "text/csv" in exported.content_type
    assert "Прочитал 20 страниц" in exported.get_data(as_text=True)


def test_dashboard_shows_achievements(client):
    register_and_login(client)
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert "Достижения" in response.get_data(as_text=True)
