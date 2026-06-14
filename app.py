import json
import os
import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime
from functools import wraps

from flask import (Flask, g, jsonify, redirect, render_template_string,
                   request, send_from_directory, session, url_for)

app = Flask(__name__)

_BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH  = os.environ.get("DB_PATH",  os.path.join(_BASE, "survey.db"))
KML_PATH = os.environ.get("KML_PATH", os.path.join(_BASE, "data", "SURVEY_GRID.kml"))

app.secret_key     = os.environ.get("SECRET_KEY", "dev-secret-change-in-production")
ADMIN_PASSWORD     = os.environ.get("ADMIN_PASSWORD", "admin123")


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


_LOGIN_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Admin Login</title>
  <style>
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: system-ui, sans-serif;
      background: #0a0f1e;
      color: #e0e0e0;
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
    }
    .card {
      background: #16213e;
      border: 1px solid #0f3460;
      border-radius: 16px;
      padding: 40px 36px;
      width: 100%;
      max-width: 340px;
      text-align: center;
    }
    h1 { font-size: 20px; margin-bottom: 6px; }
    p  { font-size: 13px; color: #888; margin-bottom: 24px; }
    input[type=password] {
      width: 100%;
      padding: 12px 14px;
      background: #0f1e36;
      border: 2px solid #0f3460;
      border-radius: 8px;
      color: #fff;
      font-size: 16px;
      margin-bottom: 12px;
    }
    input[type=password]:focus { outline: none; border-color: #4363d8; }
    button {
      width: 100%;
      padding: 12px;
      background: #4363d8;
      color: #fff;
      border: none;
      border-radius: 8px;
      font-size: 15px;
      font-weight: 700;
      cursor: pointer;
    }
    button:hover { background: #2a4ab5; }
    .error { color: #f87171; font-size: 13px; margin-bottom: 10px; }
  </style>
</head>
<body>
  <div class="card">
    <h1>GIS Grid Admin</h1>
    <p>Enter the admin password to continue.</p>
    {% if error %}<div class="error">{{ error }}</div>{% endif %}
    <form method="post">
      <input type="password" name="password" placeholder="Password" autofocus>
      <button type="submit">Log In</button>
    </form>
  </div>
</body>
</html>"""


def get_db():
    if "db" not in g:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(e=None):
    db = g.pop("db", None)
    if db:
        db.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cells (
            id    TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            geojson TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS assignments (
            group_id TEXT NOT NULL,
            cell_id  TEXT NOT NULL,
            PRIMARY KEY (group_id, cell_id)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS locations (
            group_id  TEXT PRIMARY KEY,
            lat       REAL NOT NULL,
            lng       REAL NOT NULL,
            timestamp TEXT NOT NULL
        )"""
    )
    conn.commit()

    count = conn.execute("SELECT COUNT(*) FROM cells").fetchone()[0]
    if count == 0:
        _load_kml(conn)
    conn.close()


def _parse_coords(text):
    coords = []
    for triplet in text.strip().split():
        parts = triplet.split(",")
        if len(parts) >= 2:
            coords.append([float(parts[0]), float(parts[1])])
    return coords


def _load_kml(conn):
    NS = {"kml": "http://www.opengis.net/kml/2.2"}
    tree = ET.parse(KML_PATH)
    root = tree.getroot()
    placemarks = root.findall(".//kml:Placemark", NS)

    rows = []
    seq = 0
    for pm in placemarks:
        polygon_el = pm.find(".//kml:Polygon", NS)
        if polygon_el is None:
            continue

        name_el = pm.find("kml:name", NS)
        desc_el = pm.find("kml:description", NS)

        name = (name_el.text or "").strip() if name_el is not None else ""

        oid = None
        if desc_el is not None and desc_el.text:
            m = re.search(r"OID\s+(\d+)", desc_el.text)
            if m:
                oid = m.group(1)

        if name:
            cell_id = name
            label = name
        elif oid:
            cell_id = f"OID-{oid}"
            label = f"Cell {oid}"
        else:
            seq += 1
            cell_id = f"SEQ-{seq}"
            label = f"Cell S{seq}"

        outer = polygon_el.find(
            ".//kml:outerBoundaryIs/kml:LinearRing/kml:coordinates", NS
        )
        if outer is None:
            continue

        coords = _parse_coords(outer.text)
        if not coords:
            continue

        geojson = json.dumps({"type": "Polygon", "coordinates": [coords]})
        rows.append((cell_id, label, geojson))

    conn.executemany(
        "INSERT OR IGNORE INTO cells (id, label, geojson) VALUES (?, ?, ?)", rows
    )
    conn.commit()
    print(f"Loaded {len(rows)} cells from KML")


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/login", methods=["GET", "POST"])
def login():
    error = ""
    if request.method == "POST":
        if request.form.get("password") == ADMIN_PASSWORD:
            session["admin"] = True
            return redirect(url_for("admin"))
        error = "Incorrect password."
    return render_template_string(_LOGIN_HTML, error=error)


@app.route("/logout")
def logout():
    session.pop("admin", None)
    return redirect(url_for("login"))


@app.route("/")
@login_required
def admin():
    return send_from_directory("templates", "admin.html")


@app.route("/student")
def student():
    return send_from_directory("templates", "student.html")


@app.route("/api/grid")
def api_grid():
    db = get_db()
    cells = db.execute("SELECT id, label, geojson FROM cells").fetchall()
    features = [
        {
            "type": "Feature",
            "id": c["id"],
            "properties": {"cell_id": c["id"], "label": c["label"]},
            "geometry": json.loads(c["geojson"]),
        }
        for c in cells
    ]
    return jsonify({"type": "FeatureCollection", "features": features})


@app.route("/api/assignments", methods=["GET"])
def get_assignments():
    db = get_db()
    rows = db.execute(
        "SELECT group_id, cell_id FROM assignments ORDER BY group_id"
    ).fetchall()
    result = {}
    for row in rows:
        result.setdefault(row["group_id"], []).append(row["cell_id"])
    return jsonify(result)


@app.route("/api/assignments", methods=["POST"])
def post_assignments():
    data = request.get_json(force=True)
    group_id = str(data.get("group_id", "")).strip()
    cell_ids = data.get("cell_ids", [])

    if not group_id:
        return jsonify({"error": "group_id required"}), 400
    if not isinstance(cell_ids, list) or not cell_ids:
        return jsonify({"error": "cell_ids must be a non-empty list"}), 400

    db = get_db()
    db.execute("DELETE FROM assignments WHERE group_id = ?", (group_id,))
    db.executemany(
        "INSERT OR IGNORE INTO assignments (group_id, cell_id) VALUES (?, ?)",
        [(group_id, cid) for cid in cell_ids],
    )
    db.commit()
    return jsonify({"ok": True, "group_id": group_id, "cell_ids": cell_ids})


@app.route("/api/assignments/<group_id>", methods=["DELETE"])
def delete_assignment(group_id):
    db = get_db()
    db.execute("DELETE FROM assignments WHERE group_id = ?", (group_id,))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/assignments/import", methods=["POST"])
def import_assignments():
    data = request.get_json(force=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected JSON object {group_id: [cell_ids]}"}), 400
    db = get_db()
    db.execute("DELETE FROM assignments")
    for group_id, cell_ids in data.items():
        if isinstance(cell_ids, list):
            db.executemany(
                "INSERT OR IGNORE INTO assignments (group_id, cell_id) VALUES (?, ?)",
                [(str(group_id), str(cid)) for cid in cell_ids],
            )
    db.commit()
    return jsonify({"ok": True, "groups_imported": len(data)})


@app.route("/api/location", methods=["POST"])
def post_location():
    data = request.get_json(force=True)
    group_id = str(data.get("group_id", "")).strip()
    if not group_id:
        return jsonify({"error": "group_id required"}), 400
    try:
        lat = float(data["lat"])
        lng = float(data["lng"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "lat and lng required as numbers"}), 400

    timestamp = data.get("timestamp") or datetime.utcnow().isoformat()
    db = get_db()
    db.execute(
        "INSERT OR REPLACE INTO locations (group_id, lat, lng, timestamp) VALUES (?, ?, ?, ?)",
        (group_id, lat, lng, timestamp),
    )
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/locations")
def get_locations():
    db = get_db()
    rows = db.execute(
        "SELECT group_id, lat, lng, timestamp FROM locations"
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/locations/<group_id>")
def get_location_for_group(group_id):
    db = get_db()
    row = db.execute(
        "SELECT group_id, lat, lng, timestamp FROM locations WHERE group_id = ?",
        (group_id,),
    ).fetchone()
    if row is None:
        return jsonify({"error": "not found"}), 404
    return jsonify(dict(row))


# ── Startup ───────────────────────────────────────────────────────────────────

with app.app_context():
    init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(debug=True, host="0.0.0.0", port=port)
