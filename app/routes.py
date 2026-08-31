"""
HTTP layer. Deliberately thin -- every route does three things:
  1. open a per-request DB connection
  2. call into app.booking (the only place with real logic)
  3. translate the result (or exception) into a JSON response + status code

No business logic lives here. If you're defending this code and someone
asks "where does the invariant actually get enforced?", the answer is
never this file -- it's app/booking.py.
"""
from flask import Blueprint, current_app, g, jsonify, render_template, request

from app import booking
from app.db import get_connection

bp = Blueprint("api", __name__)


def get_db():
    if "db" not in g:
        g.db = get_connection(current_app.config["DB_PATH"])
    return g.db


@bp.teardown_app_request
def close_db(exception=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


@bp.route("/slots", methods=["GET"])
def list_slots():
    conn = get_db()
    slots = booking.list_available_slots(conn)
    return jsonify({"slots": slots}), 200


@bp.route("/slots/<int:slot_id>", methods=["GET"])
def view_slot(slot_id):
    conn = get_db()
    try:
        slot = booking.get_slot(conn, slot_id)
        return jsonify(slot), 200
    except booking.NotFoundError as e:
        return jsonify({"error": str(e)}), 404


@bp.route("/slots/<int:slot_id>/book", methods=["POST"])
def book_slot(slot_id):
    conn = get_db()
    data = request.get_json(silent=True) or {}
    customer_name = data.get("customer_name")
    contact = data.get("contact")

    try:
        result = booking.create_booking(conn, slot_id, customer_name, contact)
        return jsonify(result), 201
    except booking.ValidationError as e:
        return jsonify({"error": str(e)}), 400
    except booking.NotFoundError as e:
        return jsonify({"error": str(e)}), 404
    except booking.ConflictError as e:
        return jsonify({"error": str(e)}), 409


@bp.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
def cancel_booking(booking_id):
    conn = get_db()
    try:
        result = booking.cancel_booking(conn, booking_id)
        return jsonify(result), 200
    except booking.NotFoundError as e:
        return jsonify({"error": str(e)}), 404
    except booking.ConflictError as e:
        return jsonify({"error": str(e)}), 409


@bp.route("/bookings/<int:booking_id>", methods=["GET"])
def view_booking(booking_id):
    conn = get_db()
    try:
        b = booking.get_booking(conn, booking_id)
        return jsonify(b), 200
    except booking.NotFoundError as e:
        return jsonify({"error": str(e)}), 404


@bp.route("/", methods=["GET"])
def index():
    return render_template("index.html")
