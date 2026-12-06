import os
from datetime import datetime, timezone
from dotenv import load_dotenv
from flask import Flask, render_template, jsonify
from pymongo import MongoClient

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

MONGO_URI = os.getenv("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "epic_monitor")

if not MONGO_URI:
    raise ValueError("Hiányzik a MONGO_URI!")

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static"),
)
client = MongoClient(MONGO_URI)
db = client[DB_NAME]
products_col = db["products"]
alerts_col = db["price_alerts"]


def format_relative_time(dt):
    """Emberi olvasásra alkalmas időbélyeg (pl. '45 mp-e' vagy '2 perce')."""
    if not dt:
        return "Ismeretlen"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    diff = int((datetime.now(timezone.utc) - dt).total_seconds())
    if diff < 60:
        return f"{max(0, diff)} mp-e"
    if diff < 3600:
        return f"{diff // 60} perce"
    if diff < 86400:
        return f"{diff // 3600} órája"
    return f"{diff // 86400} napja"


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status")
def api_status():
    # Legutóbb ellenőrzött tétel (ebből látszik, hogy él-e a háttérfolyamat)
    latest_product = products_col.find_one(sort=[("last_checked", -1)])
    last_checked_dt = latest_product.get("last_checked") if latest_product else None

    is_online = False
    if last_checked_dt:
        if last_checked_dt.tzinfo is None:
            last_checked_dt = last_checked_dt.replace(tzinfo=timezone.utc)
        # Ha 5 percen belül volt frissítés, akkor zöld (Élő) státuszt mutatunk
        is_online = (datetime.now(timezone.utc) - last_checked_dt).total_seconds() < 300

    total_products = products_col.count_documents({})
    total_alerts = alerts_col.count_documents({})

    # Legutóbbi 25 érvényes riasztás (kizárva a régi teszt / 90% alatti zuhanás rekordokat)
    alerts = []
    for a in alerts_col.find().sort("detected_at", -1).limit(50):
        name = (a.get("name") or a.get("title") or "").strip()
        alert_type = a.get("alert_type", "BAKI")
        prev_price = a.get("previous_price_huf") or a.get("normal_price_huf") or 0
        curr_price = a.get("current_price_huf") or a.get("glitch_price_huf") or 0
        drop_pct = a.get("drop_percent", 0)
        url = a.get("url") or "#"

        # Érvénytelen / 0 Ft-os vagy régi (<90%) árzuhanás rekordok kiszűrése
        if not name or curr_price <= 0:
            continue
        if alert_type == "ZUHANAS" and drop_pct < 90.0:
            continue

        det = a.get("detected_at")
        alerts.append({
            "name": name,
            "alert_type": alert_type,
            "previous_price": prev_price,
            "current_price": curr_price,
            "drop_percent": drop_pct,
            "url": url,
            "time_ago": format_relative_time(det),
            "exact_time": det.strftime("%Y-%m-%d %H:%M UTC") if det else ""
        })
        if len(alerts) >= 25:
            break

    total_alerts = len(alerts) if total_alerts <= 50 else alerts_col.count_documents({
        "current_price_huf": {"$gt": 0},
        "$or": [
            {"alert_type": "BAKI"},
            {"alert_type": "ZUHANAS", "drop_percent": {"$gte": 90.0}},
        ],
    })

    # Legutóbb frissített 120 HUF termék
    products = []
    for p in products_col.find().sort("last_checked", -1).limit(120):
        chk = p.get("last_checked")
        normal_p = p.get("normal_price_huf", 0)
        last_p = p.get("last_price_huf", 0)
        discount_pct = round((1 - (last_p / normal_p)) * 100) if normal_p > last_p > 0 else 0
        products.append({
            "title": p.get("title", ""),
            "offer_type": p.get("offer_type", ""),
            "normal_price": normal_p,
            "last_price": last_p,
            "discount_pct": discount_pct,
            "url": p.get("url", "#"),
            "time_ago": format_relative_time(chk)
        })

    return jsonify({
        "is_online": is_online,
        "last_heartbeat": format_relative_time(last_checked_dt),
        "total_products": total_products,
        "total_alerts": total_alerts,
        "alerts": alerts,
        "products": products,
    })


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
