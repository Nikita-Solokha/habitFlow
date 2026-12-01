import os
import csv
import io
from flask import Response
from dotenv import load_dotenv

load_dotenv()
from datetime import date, datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, abort
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from flask_wtf import FlaskForm
from flask_wtf.csrf import CSRFProtect
from wtforms import StringField, PasswordField, TextAreaField, BooleanField, SubmitField
from wtforms.validators import DataRequired, Email, Length, EqualTo
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

db = SQLAlchemy()
csrf = CSRFProtect()
login_manager = LoginManager()

class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-this-secret-before-deployment")
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///habit_tracker.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("COOKIE_SECURE", "0") == "1"
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(40), unique=True, nullable=False, index=True)
    email = db.Column(db.String(254), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    habits = db.relationship("Habit", back_populates="owner", cascade="all, delete-orphan", lazy="select")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Habit(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    description = db.Column(db.String(240), nullable=False, default="")
    target_daily = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    owner = db.relationship("User", back_populates="habits")
    logs = db.relationship("HabitLog", back_populates="habit", cascade="all, delete-orphan", lazy="select")
    __table_args__ = (db.Index("ix_habit_user_created", "user_id", "created_at"),)

class HabitLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    log_date = db.Column(db.Date, nullable=False, default=date.today, index=True)
    completed = db.Column(db.Boolean, nullable=False, default=False)
    notes = db.Column(db.String(500), nullable=False, default="")
    habit_id = db.Column(db.Integer, db.ForeignKey("habit.id", ondelete="CASCADE"), nullable=False, index=True)
    habit = db.relationship("Habit", back_populates="logs")
    __table_args__ = (db.UniqueConstraint("habit_id", "log_date", name="uq_habit_log_day"),
                      db.Index("ix_log_habit_date", "habit_id", "log_date"))

class RegisterForm(FlaskForm):
    username = StringField("Имя пользователя", validators=[DataRequired(), Length(min=3, max=40)])
    email = StringField("Email", validators=[DataRequired(), Email(), Length(max=254)])
    password = PasswordField("Пароль", validators=[DataRequired(), Length(min=8, max=128)])
    submit = SubmitField("Создать аккаунт")

class LoginForm(FlaskForm):
    username = StringField("Имя пользователя", validators=[DataRequired()])
    password = PasswordField("Пароль", validators=[DataRequired()])
    submit = SubmitField("Войти")

class HabitForm(FlaskForm):
    name = StringField("Название", validators=[DataRequired(), Length(min=1, max=80)])
    description = TextAreaField("Описание", validators=[Length(max=240)])
    target_daily = BooleanField("Ежедневная привычка", default=True)
    submit = SubmitField("Сохранить")

def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True, static_folder="../static", static_url_path="/static")
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
    os.makedirs(app.instance_path, exist_ok=True)
    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "login"
    login_manager.login_message = "Войдите, чтобы продолжить."
    login_manager.login_message_category = "info"

    def streak_metrics(habit_id, today):
        completed_dates = {
            row.log_date for row in HabitLog.query.filter_by(habit_id=habit_id, completed=True)
            .filter(HabitLog.log_date <= today).order_by(HabitLog.log_date.desc()).all()
        }
        cursor = today if today in completed_dates else today - timedelta(days=1)
        current = 0
        while cursor in completed_dates:
            current += 1
            cursor -= timedelta(days=1)
        best = 0
        run = 0
        previous = None
        for day in sorted(completed_dates):
            if previous is not None and day == previous + timedelta(days=1):
                run += 1
            else:
                run = 1
            best = max(best, run)
            previous = day
        return current, best

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    def owned_habit(habit_id):
        habit = db.session.get(Habit, habit_id)
        if not habit:
            abort(404)
        if habit.user_id != current_user.id:
            abort(403)
        return habit

    @app.get("/")
    def index():
        return redirect(url_for("dashboard" if current_user.is_authenticated else "login"))

    @app.route("/register", methods=["GET", "POST"])
    def register():
        form = RegisterForm()
        if form.validate_on_submit():
            username = form.username.data.strip()
            email = form.email.data.strip().lower()
            if User.query.filter(func.lower(User.username) == username.lower()).first():
                flash("Это имя пользователя уже занято.", "error")
            elif User.query.filter_by(email=email).first():
                flash("Этот email уже зарегистрирован.", "error")
            else:
                user = User(username=username, email=email)
                user.set_password(form.password.data)
                db.session.add(user)
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    flash("Имя пользователя или email уже используется.", "error")
                else:
                    flash("Аккаунт создан. Теперь войдите.", "success")
                    return redirect(url_for("login"))
        return render_template("register.html", form=form)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        form = LoginForm()
        if form.validate_on_submit():
            user = User.query.filter(func.lower(User.username) == form.username.data.strip().lower()).first()
            if user and user.check_password(form.password.data):
                login_user(user, remember=False, fresh=True)
                flash(f"Рады видеть, {user.username}!", "success")
                return redirect(url_for("dashboard"))
            flash("Неверное имя пользователя или пароль.", "error")
        return render_template("login.html", form=form)

    @app.post("/logout")
    @login_required
    def logout():
        logout_user()
        flash("Вы вышли из аккаунта.", "info")
        return redirect(url_for("login"))

    @app.get("/dashboard")
    @login_required
    def dashboard():
        today = date.today()
        habits = Habit.query.filter_by(user_id=current_user.id).order_by(Habit.created_at.desc()).all()
        logs = HabitLog.query.filter(HabitLog.habit_id.in_([h.id for h in habits] or [-1]),
                                     HabitLog.log_date == today).all()
        log_by_habit = {log.habit_id: log for log in logs}
        status = []
        for habit in habits:
            log = log_by_habit.get(habit.id)
            if log is None:
                log = HabitLog(habit_id=habit.id, log_date=today, completed=False)
                db.session.add(log)
                status.append({"habit": habit, "log": log, "completed": False})
            else:
                status.append({"habit": habit, "log": log, "completed": log.completed})
        for item in status:
            current_streak, best_streak = streak_metrics(item["habit"].id, today)
            item["current_streak"] = current_streak
            item["best_streak"] = best_streak
            item["note"] = log_by_habit.get(item["habit"].id).notes if log_by_habit.get(item["habit"].id) else ""
        db.session.commit()
        weekly = []
        for offset in range(6, -1, -1):
            day = today - timedelta(days=offset)
            completed = HabitLog.query.join(Habit).filter(Habit.user_id == current_user.id,
                           HabitLog.log_date == day, HabitLog.completed.is_(True)).count()
            total = len(habits)
            weekly.append({"date": day.strftime("%d.%m"), "completed": completed,
                           "total": total, "percentage": round(completed / total * 100) if total else 0})
        done = sum(1 for item in status if item["completed"])
        all_logs = HabitLog.query.join(Habit).filter(Habit.user_id == current_user.id,
                                                    HabitLog.completed.is_(True)).count()
        achievement_candidates = [
            ("Первый шаг", all_logs >= 1, "Первая выполненная привычка"),
            ("Неделя силы", any(x["best_streak"] >= 7 for x in status), "Серия 7 дней"),
            ("Месяц дисциплины", any(x["best_streak"] >= 30 for x in status), "Серия 30 дней"),
            ("100 отметок", all_logs >= 100, "100 выполненных дней"),
        ]
        achievements = [{"name": name, "earned": earned, "description": description}
                       for name, earned, description in achievement_candidates]
        return render_template("index.html", habit_status=status, weekly_data=weekly,
                               today=today, done=done, total=len(habits),
                               achievements=achievements, all_logs=all_logs)

    @app.route("/habits/new", methods=["GET", "POST"])
    @login_required
    def add_habit():
        form = HabitForm()
        if form.validate_on_submit():
            habit = Habit(name=form.name.data.strip(), description=(form.description.data or "").strip(),
                          target_daily=form.target_daily.data, user_id=current_user.id)
            db.session.add(habit)
            db.session.commit()
            flash("Привычка добавлена.", "success")
            return redirect(url_for("dashboard"))
        return render_template("habit_form.html", form=form, page_title="Новая привычка")

    @app.route("/habits/<int:habit_id>/edit", methods=["GET", "POST"])
    @login_required
    def edit_habit(habit_id):
        habit = owned_habit(habit_id)
        form = HabitForm(obj=habit)
        if form.validate_on_submit():
            habit.name = form.name.data.strip()
            habit.description = (form.description.data or "").strip()
            habit.target_daily = form.target_daily.data
            db.session.commit()
            flash("Изменения сохранены.", "success")
            return redirect(url_for("dashboard"))
        return render_template("habit_form.html", form=form, page_title="Редактировать привычку")

    @app.post("/habits/<int:habit_id>/delete")
    @login_required
    def delete_habit(habit_id):
        habit = owned_habit(habit_id)
        db.session.delete(habit)
        db.session.commit()
        flash("Привычка удалена.", "info")
        return redirect(url_for("dashboard"))

    @app.post("/habits/<int:habit_id>/toggle")
    @login_required
    def toggle_habit(habit_id):
        habit = owned_habit(habit_id)
        today = date.today()
        log = HabitLog.query.filter_by(habit_id=habit.id, log_date=today).first()
        if log is None:
            log = HabitLog(habit_id=habit.id, log_date=today, completed=True)
            db.session.add(log)
        else:
            log.completed = not log.completed
        db.session.commit()
        flash("Отметка обновлена.", "success")
        return redirect(url_for("dashboard"))

    @app.post("/habits/<int:habit_id>/calendar-toggle")
    @login_required
    def calendar_toggle(habit_id):
        habit = owned_habit(habit_id)
        raw_day = (request.form.get("log_date") or "").strip()
        try:
            selected_day = date.fromisoformat(raw_day)
        except ValueError:
            abort(400)
        today = date.today()
        if selected_day > today or selected_day < today - timedelta(days=365):
            abort(400)
        log = HabitLog.query.filter_by(habit_id=habit.id, log_date=selected_day).first()
        if log is None:
            log = HabitLog(habit_id=habit.id, log_date=selected_day, completed=True)
            db.session.add(log)
        else:
            log.completed = not log.completed
        db.session.commit()
        flash(f"История обновлена: {selected_day.strftime('%d.%m.%Y')}.", "success")
        return redirect(url_for("stats"))

    @app.get("/stats")
    @login_required
    def stats():
        habits = Habit.query.filter_by(user_id=current_user.id).order_by(Habit.created_at).all()
        today = date.today()
        start = today - timedelta(days=29)
        ids = [h.id for h in habits]
        logs = HabitLog.query.filter(HabitLog.habit_id.in_(ids or [-1]),
                                     HabitLog.log_date.between(start, today)).all()
        by_key = {(log.habit_id, log.log_date): log.completed for log in logs}
        chart_data = []
        for habit in habits:
            rows = [{"date": (today - timedelta(days=i)).isoformat(),
                     "completed": bool(by_key.get((habit.id, today - timedelta(days=i)), False))}
                    for i in range(29, -1, -1)]
            completed = sum(row["completed"] for row in rows)
            current_streak, best_streak = streak_metrics(habit.id, today)
            calendar_rows = []
            for offset in range(29, -1, -1):
                day = today - timedelta(days=offset)
                calendar_rows.append({"date": day.isoformat(), "label": day.strftime("%d"),
                                      "weekday": day.strftime("%a").upper(),
                                      "completed": bool(by_key.get((habit.id, day), False)),
                                      "is_today": day == today})
            chart_data.append({"id": habit.id, "name": habit.name, "target_daily": habit.target_daily,
                              "logs": rows, "calendar": calendar_rows,
                              "current_streak": current_streak, "best_streak": best_streak,
                              "completion_percent": round(completed / 30 * 100, 1),
                              "completed_days": completed})
        total = len(habits)
        today_done = sum(1 for h in habits if by_key.get((h.id, today), False))
        return render_template("stats.html", chart_data=chart_data, total_habits=total,
                               today_rate=round(today_done / total * 100, 1) if total else 0,
                               today_done=today_done)


    @app.post("/habits/<int:habit_id>/note")
    @login_required
    def save_habit_note(habit_id):
        habit = owned_habit(habit_id)
        note = (request.form.get("notes") or "").strip()
        if len(note) > 500:
            flash("Заметка не должна превышать 500 символов.", "error")
            return redirect(url_for("dashboard"))
        today = date.today()
        log = HabitLog.query.filter_by(habit_id=habit.id, log_date=today).first()
        if log is None:
            log = HabitLog(habit_id=habit.id, log_date=today, completed=False)
            db.session.add(log)
        log.notes = note
        db.session.commit()
        flash("Заметка сохранена.", "success")
        return redirect(url_for("dashboard"))

    @app.get("/stats/export.csv")
    @login_required
    def export_stats_csv():
        output = io.StringIO(newline="")
        writer = csv.writer(output, delimiter=";")
        writer.writerow(["Привычка", "Дата", "Выполнено", "Заметка"])
        logs = HabitLog.query.join(Habit).filter(Habit.user_id == current_user.id).order_by(
            Habit.name, HabitLog.log_date).all()
        for log in logs:
            writer.writerow([log.habit.name, log.log_date.isoformat(),
                            "Да" if log.completed else "Нет", log.notes])
        response = Response("\ufeff" + output.getvalue(), mimetype="text/csv; charset=utf-8")
        response.headers["Content-Disposition"] = "attachment; filename=habitflow-history.csv"
        return response

    @app.get("/health")
    def health():
        return {"status": "ok"}, 200

    @app.cli.command("init-db")
    def init_db():
        db.create_all()
        print("Database tables created.")

    return app

app = create_app()
if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", 5000)), debug=os.getenv("FLASK_DEBUG") == "1")
