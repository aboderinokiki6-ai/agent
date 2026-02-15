from __future__ import annotations

from flask import Blueprint, abort, redirect, render_template, url_for
from flask_login import current_user, login_required

from .models import Order


pages_bp = Blueprint("pages", __name__)


@pages_bp.get("/")
def home_page():
    if current_user.is_authenticated:
        return redirect(url_for("pages.dashboard_page"))
    return redirect(url_for("pages.login_page"))


@pages_bp.get("/register")
def register_page():
    if current_user.is_authenticated:
        return redirect(url_for("pages.dashboard_page"))
    return render_template("register.html")


@pages_bp.get("/login")
def login_page():
    if current_user.is_authenticated:
        return redirect(url_for("pages.dashboard_page"))
    return render_template("login.html")


@pages_bp.get("/dashboard")
@login_required
def dashboard_page():
    return render_template("dashboard.html")


@pages_bp.get("/orders/new")
@login_required
def new_order_page():
    return render_template("order_new.html")


@pages_bp.get("/orders/<order_id>")
@login_required
def order_detail_page(order_id: str):
    order = Order.query.filter_by(id=order_id, user_id=current_user.id).first()
    if not order:
        abort(404)
    return render_template("order_detail.html", order_id=order_id)
