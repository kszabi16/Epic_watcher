import json
import os
import subprocess
import sys
import signal
import threading
import time
import random
import urllib.request
from urllib.parse import quote_plus
from datetime import datetime, timezone
from dotenv import load_dotenv
from pymongo import MongoClient
from curl_cffi import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RUNTIME_DIR = os.path.join(BASE_DIR, ".runtime")
LOG_FILE = os.path.join(BASE_DIR, "watcher.log")

# 1. Konfiguráció betöltése (mindig a szkript saját mappájából)
load_dotenv(os.path.join(BASE_DIR, ".env"))
MONGO_URI = os.getenv("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "epic_monitor")
NTFY_TOPIC = (os.getenv("NTFY_TOPIC") or "").strip().strip('"').strip("'")

client = None
db = None
products_col = None
alerts_col = None


def log_event(message):
    """Konzolra és a watcher.log fájlba is naplóz (pythonw.exe háttérfuttatáshoz)."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {message}"
    try:
        print(line)
    except Exception:
        pass
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 1_000_000:
            with open(LOG_FILE, "rb") as f:
                f.seek(-500_000, os.SEEK_END)
                tail = f.read()
            with open(LOG_FILE, "wb") as f:
                f.write(tail)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def init_mongodb():
    """MongoDB kapcsolat inicializálása (csak a fő figyelő folyamatban)."""
    global client, db, products_col, alerts_col
    if not MONGO_URI:
        raise ValueError("Hiányzik a MONGO_URI a .env fájlból!")
    if client is None:
        client = MongoClient(MONGO_URI)
        db = client[DB_NAME]
        products_col = db["products"]
        alerts_col = db["price_alerts"]

# Alapból ingyenes, demó vagy technikai tételek kizárása
IGNORED_TITLES = {
    "Fortnite",
    "Fortnite Save the World",
    "Fortnite OG",
    "Unreal Editor For Fortnite",
    "400 V-Bucks (Comp)"
}

EXTRA_KEYWORDS = ("soundtrack", "artbook", "art book", "wallpaper", "ost", "demo", "trial")

URL = "https://store.epicgames.com/graphql"
HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
}


def format_huf(amount):
    """Magyar formátumú HUF kiírás (pl. 27 000 Ft)."""
    return f"{round(amount):,}".replace(",", " ") + " Ft"


def build_store_url(item):
    """Összerakja a közvetlen magyar Epic Games Store URL-t az adott ajánlathoz/akcióhoz."""
    title = item.get("title", "")
    offer_type = item.get("offerType", "")
    categories = [c.get("path", "") for c in (item.get("categories") or []) if isinstance(c, dict)]
    is_bundle = (offer_type == "BUNDLE") or any(p.startswith("bundles") for p in categories)
    prefix = "bundles" if is_bundle else "p"

    # 1. offerMappings: közvetlenül az adott akciós kiadásra / csomagra / DLC-re mutat
    for m in (item.get("offerMappings") or []):
        slug = m.get("pageSlug")
        if slug:
            clean_slug = slug.replace("/home", "").strip("/")
            return f"https://store.epicgames.com/hu/{prefix}/{clean_slug}"

    # 2. catalogNs mappings: alapjáték termékoldala
    mappings = (item.get("catalogNs") or {}).get("mappings") or []
    for m in mappings:
        if m.get("pageType") == "productHome" and m.get("pageSlug"):
            clean_slug = m["pageSlug"].replace("/home", "").strip("/")
            return f"https://store.epicgames.com/hu/{prefix}/{clean_slug}"

    # 3. productSlug
    product_slug = item.get("productSlug")
    if product_slug:
        clean_slug = product_slug.replace("/home", "").strip("/")
        return f"https://store.epicgames.com/hu/{prefix}/{clean_slug}"

    # 4. urlSlug (ha olvasható slug, nem csak technikai hash)
    url_slug = item.get("urlSlug")
    if url_slug and "-" in url_slug:
        clean_slug = url_slug.replace("/home", "").strip("/")
        return f"https://store.epicgames.com/hu/{prefix}/{clean_slug}"

    # 5. V-Bucks vagy Fortnite csomag fallback
    if "V-Bucks" in title or "Fortnite" in title:
        return "https://store.epicgames.com/hu/p/fortnite--vbucks"

    return f"https://store.epicgames.com/hu/browse?q={quote_plus(title)}"


def fetch_epic_items(
    keywords="",
    count=60,
    sort_by="relevancy",
    sort_dir="DESC",
    on_sale=False,
    start=0,
    price_range=None,
):
    """Lekérdezi az Epic Games Store katalógusát magyar (HUF) régióval, rendezéssel és lapozással."""
    variables = {
        "country": "HU",
        "locale": "hu",
        "keywords": keywords,
        "count": count,
        "sortBy": sort_by,
        "sortDir": sort_dir,
        "start": start,
    }
    if on_sale:
        variables["onSale"] = True
    if price_range:
        variables["priceRange"] = price_range

    payload = {
        "query": """
        query searchStoreQuery(
          $country: String!,
          $locale: String!,
          $keywords: String,
          $count: Int,
          $sortBy: String,
          $sortDir: String,
          $onSale: Boolean,
          $start: Int,
          $priceRange: String
        ) {
          Catalog {
            searchStore(
              country: $country,
              locale: $locale,
              keywords: $keywords,
              count: $count,
              sortBy: $sortBy,
              sortDir: $sortDir,
              onSale: $onSale,
              start: $start,
              priceRange: $priceRange
            ) {
              elements {
                title
                id
                namespace
                offerType
                urlSlug
                productSlug
                categories {
                  path
                }
                offerMappings {
                  pageSlug
                  pageType
                }
                catalogNs {
                  mappings(pageType: "productHome") {
                    pageSlug
                    pageType
                  }
                }
                price(country: $country) {
                  totalPrice {
                    discountPrice
                    originalPrice
                    currencyCode
                    fmtPrice(locale: $locale) {
                      originalPrice
                      discountPrice
                    }
                  }
                }
              }
            }
          }
        }
        """,
        "variables": variables,
    }

    response = requests.post(URL, json=payload, headers=HEADERS, impersonate="chrome", timeout=20)
    if response.status_code != 200:
        print(f"[FIGYELEM] API státuszkód ({sort_by} {sort_dir}): {response.status_code}")
        return []

    data = response.json()
    return data.get("data", {}).get("Catalog", {}).get("searchStore", {}).get("elements", [])


def send_status_notification(title, message, priority=3, tags=None, timeout=6):
    """Állapotjelző (indítás/leállás) push értesítést küld az ntfy.sh-n keresztül (fallbackkel)."""
    if not NTFY_TOPIC:
        log_event("FIGYELEM: NTFY_TOPIC nincs megadva, állapotértesítés kihagyva.")
        return False

    payload = {
        "topic": NTFY_TOPIC,
        "title": title,
        "message": message,
        "priority": priority,
        "tags": tags or ["information_source"],
    }

    # 1. Elsődleges küldés curl_cffi-vel
    try:
        resp = requests.post("https://ntfy.sh/", json=payload, timeout=timeout)
        if resp.status_code == 200:
            log_event(f"[OK] Állapotértesítés elküldve ({title})")
            return True
        log_event(f"[FIGYELEM] ntfy állapotértesítés státuszkód: {resp.status_code}")
    except Exception as e:
        log_event(f"[FIGYELEM] curl_cffi ntfy hiba, próba urllib-bel: {e}")

    # 2. Tartalék küldés beépített urllib-bel (leálláskor még gyorsabb és függőségmentes)
    try:
        raw_data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            "https://ntfy.sh/",
            data=raw_data,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status == 200:
                log_event(f"[OK] Állapotértesítés elküldve urllib-bel ({title})")
                return True
    except Exception as e2:
        log_event(f"[HIBA] Nem sikerült elküldeni az állapotértesítést: {e2}")

    return False


def send_iphone_notification(title, previous_price, current_price, drop_percent, alert_kind, store_url):
    """Azonnali push értesítést küld telefonra: legelöl a játék/DLC nevével és kattintható linkkel."""
    if not NTFY_TOPIC:
        return

    curr_fmt = format_huf(current_price)
    prev_fmt = format_huf(previous_price)

    # Az értesítés címének legelején maga a játék / DLC / Add-on neve áll
    notif_title = f"{title} — {curr_fmt}"
    priority = 5

    if alert_kind == "BAKI":
        if previous_price > current_price and drop_percent > 0:
            price_line = f"🚨 BAKI / ÁRELÍRÁS (-{drop_percent:.1f}%): {prev_fmt} -> MOST: {curr_fmt}"
        else:
            price_line = f"🚨 BAKI / ÁRELÍRÁS: MOST {curr_fmt}!"
    else:
        price_line = f"🔥 ÁRZUHANÁS (-{drop_percent:.1f}%): {prev_fmt} -> MOST: {curr_fmt}"

    # A link bekerül:
    # 1) click mezőbe (értesítésre koppintva azonnal nyílik a telefon böngészőjében)
    # 2) actions gombba (gyorsgomb az értesítésen)
    # 3) magába az üzenet szövegébe is (ntfy appban megnyitva is kattintható)
    message = (
        f"{price_line}\n\n"
        f"Akció megnyitása:\n{store_url}"
    )

    payload = {
        "topic": NTFY_TOPIC,
        "title": notif_title,
        "message": message,
        "priority": priority,
        "click": store_url,
        "actions": [
            {
                "action": "view",
                "label": "Megnyitás az Epic Store-ban",
                "url": store_url,
            }
        ],
    }

    try:
        resp = requests.post("https://ntfy.sh/", json=payload, timeout=10)
        if resp.status_code == 200:
            print("   [OK] Push értesítés (kattintható linkkel) elküldve!")
        else:
            print(f"   [FIGYELEM] ntfy válasz státuszkód: {resp.status_code}")
    except Exception as e:
        print(f"   [HIBA] Nem sikerült elküldeni a push értesítést: {e}")


def evaluate_huf_deal(title, offer_type, current_huf, reference_huf):
    """
    Eldönti, hogy az adott HUF ár baki árelírás ("BAKI") vagy nagy árzuhanás ("ZUHANAS", >=90%)-e.
    90% alatti szokásos leárazásokra None-t ad vissza, így nem küld felesleges értesítést.
    """
    title_lower = title.lower()
    is_extra = any(kw in title_lower for kw in EXTRA_KEYWORDS)

    drop_percent = 0.0
    if reference_huf > current_huf and reference_huf > 0:
        drop_percent = round((1 - (current_huf / reference_huf)) * 100, 1)

    # 1. BAKI / ÁRELÍRÁS esetek (HUF)
    is_vbucks_glitch = ("v-bucks" in title_lower and current_huf < 1000)
    is_fortnite_glitch = ("fortnite" in title_lower and current_huf < 250)
    # Deviza-elírás: ha maga az ár <= 70 Ft (pl. 19 / 29 / 59 / 69 EUR vagy USD lett HUF-ként beírva;
    # a legolcsóbb valódi 0.25$-os tétel a Store-ban ~88 Ft)
    is_currency_typo_any = (0 < current_huf <= 70 and reference_huf <= 70 and not is_extra)
    is_extreme_glitch_drop = (
        (reference_huf >= 1500 and drop_percent >= 95.0)
        or (reference_huf >= 500 and drop_percent >= 97.0)
    )

    if (
        is_vbucks_glitch
        or is_fortnite_glitch
        or is_currency_typo_any
        or is_extreme_glitch_drop
    ):
        return "BAKI", drop_percent

    # 2. NAGY ÁRZUHANÁS esetek (HUF) - minimum 90%-os küszöb!
    is_huge_percent_drop = (reference_huf >= 2000 and drop_percent >= 90.0)

    if not is_extra and is_huge_percent_drop:
        return "ZUHANAS", drop_percent

    return None, drop_percent


def trigger_alert(title, previous_price, current_price, drop_percent, alert_kind, store_url, now):
    """Riasztás mentése a MongoDB-be és azonnali push értesítés küldése."""
    alert_doc = {
        "name": title,
        "alert_type": alert_kind,
        "previous_price_huf": previous_price,
        "current_price_huf": current_price,
        "drop_percent": drop_percent,
        "currency": "HUF",
        "url": store_url,
        "detected_at": now
    }
    alerts_col.insert_one(alert_doc)

    label = "BAKI / ÁRELÍRÁS" if alert_kind == "BAKI" else f"ÁRZUHANÁS (-{drop_percent:.1f}%)"
    print("\n" + "=" * 65)
    print(f"🚨 {title} [{label}]")
    print(f"   Ár: {format_huf(previous_price)}  --->  MOST: {format_huf(current_price)}")
    print(f"   Link: {store_url}")
    print("=" * 65 + "\n")

    send_iphone_notification(title, previous_price, current_price, drop_percent, alert_kind, store_url)


def check_for_price_errors(items):
    """Feldolgozza a lekért HUF elemeket, frissíti a MongoDB-t és csak baki / nagy árzuhanás esetén riaszt."""
    now = datetime.now(timezone.utc)
    processed_count = 0

    for item in items:
        title = item.get("title", "").strip()
        offer_id = item.get("id")
        offer_type = item.get("offerType", "")

        if not offer_id or title in IGNORED_TITLES:
            continue

        price_info = (item.get("price") or {}).get("totalPrice") or {}
        # Kizárólag HUF árakat figyelünk
        if price_info.get("currencyCode") != "HUF":
            continue

        current_huf = price_info.get("discountPrice", 0) / 100
        original_huf = price_info.get("originalPrice", 0) / 100

        if current_huf <= 0:
            continue

        store_url = build_store_url(item)
        existing = products_col.find_one({"offer_id": offer_id})

        # 1. ESET: ÚJ TERMÉK
        if not existing:
            base_normal = max(current_huf, original_huf)
            alert_kind, drop_percent = evaluate_huf_deal(title, offer_type, current_huf, base_normal)

            alerted_price = None
            if alert_kind:
                trigger_alert(title, base_normal, current_huf, drop_percent, alert_kind, store_url, now)
                alerted_price = current_huf

            products_col.insert_one({
                "offer_id": offer_id,
                "title": title,
                "offer_type": offer_type,
                "normal_price_huf": base_normal,
                "last_price_huf": current_huf,
                "last_alerted_price_huf": alerted_price,
                "url": store_url,
                "last_checked": now
            })
            processed_count += 1
            continue

        # 2. ESET: MÁR ISMERT TERMÉK
        normal_price = existing.get("normal_price_huf", 0)
        last_price = existing.get("last_price_huf", 0)
        last_alerted_price = existing.get("last_alerted_price_huf")

        reference_price = max(normal_price, original_huf)
        alert_kind, drop_percent = evaluate_huf_deal(title, offer_type, current_huf, reference_price)

        # Ha az ár visszaállt normál közelébe, töröljük a korábbi riasztási emlékezőt
        if not alert_kind and reference_price > 0 and current_huf >= reference_price * 0.5:
            last_alerted_price = None

        # Csak akkor küldünk értesítést futás közben, ha változott az ár és új baki / nagy zuhanás történt
        if alert_kind and current_huf != last_price:
            if last_alerted_price is None or current_huf < last_alerted_price:
                trigger_alert(title, reference_price, current_huf, drop_percent, alert_kind, store_url, now)
                last_alerted_price = current_huf

        new_normal = max(normal_price, current_huf, original_huf)
        products_col.update_one(
            {"offer_id": offer_id},
            {
                "$set": {
                    "title": title,
                    "offer_type": offer_type,
                    "normal_price_huf": new_normal,
                    "last_price_huf": current_huf,
                    "last_alerted_price_huf": last_alerted_price,
                    "url": store_url,
                    "last_checked": now
                }
            }
        )
        processed_count += 1

    return processed_count


# Körbeforgó kulcsszavak: in-game valuták, csomagok és népszerű címek
ROTATING_KEYWORDS = [
    "Fortnite Pack",
    "Starter Pack",
    "Founder",
    "Season Pass",
    "Credits",
    "Bundle",
    "FC 26",
    "GTA",
    "Cyberpunk",
    "Rocket League",
]


def collect_cycle_items(cycle):
    """
    Körönként 10 API kérést küld 0.5–1.5 mp-es szünetekkel (~300–400 egyedi fizetős tétel):
    - 7 alap lekérdezés minden körben (köztük a legolcsóbb fizetős és akciós tételek + lapozás)
    - 3 forgó kulcsszó a ROTATING_KEYWORDS listából
    """
    queries = [
        # 1. Legolcsóbb fizetős (>= 1 Ft) tételek a teljes Store-ban (0 Ft-os ingyenesek kizárva!)
        {"keywords": "", "count": 60, "sort_by": "currentPrice", "sort_dir": "ASC", "price_range": "[100,]"},
        # 2. Legolcsóbb akciós tételek ár szerint növekvőben
        {"keywords": "", "count": 60, "sort_by": "currentPrice", "sort_dir": "ASC", "on_sale": True, "price_range": "[100,]"},
        # 3. Legnépszerűbb akciós tételek
        {"keywords": "", "count": 60, "sort_by": "relevancy", "sort_dir": "DESC", "on_sale": True},
        # 4. Legújabb fizetős megjelenések - 1. oldal
        {"keywords": "", "count": 60, "sort_by": "releaseDate", "sort_dir": "DESC", "start": 0, "price_range": "[100,]"},
        # 5. Legújabb fizetős megjelenések - 2. oldal (lapozás)
        {"keywords": "", "count": 60, "sort_by": "releaseDate", "sort_dir": "DESC", "start": 40, "price_range": "[100,]"},
        # 6. Legnépszerűbb fizetős játékok / csomagok
        {"keywords": "", "count": 60, "sort_by": "relevancy", "sort_dir": "DESC", "price_range": "[100,]"},
        # 7. V-Bucks állandó figyelés
        {"keywords": "V-Bucks", "count": 60},
    ]

    # +3 rotáló kulcsszó minden körben (így összesen 10 kérés / kör)
    rot_len = len(ROTATING_KEYWORDS)
    base_idx = ((cycle - 1) * 3) % rot_len
    selected_keywords = [ROTATING_KEYWORDS[(base_idx + offset) % rot_len] for offset in range(3)]
    for kw in selected_keywords:
        queries.append({"keywords": kw, "count": 60})

    all_items_map = {}
    for idx, q_params in enumerate(queries):
        if STOP_EVENT.is_set():
            break
        items = fetch_epic_items(**q_params)
        for item in items:
            if item.get("id"):
                all_items_map[item["id"]] = item

        # Kímélő szünet a kérések között (leállításkor azonnal megszakad)
        if idx < len(queries) - 1 and not STOP_EVENT.is_set():
            STOP_EVENT.wait(random.uniform(0.5, 1.5))

    return list(all_items_map.values()), len(queries), selected_keywords


# Globális leállás-kezelő állapot (fő folyamat + külső WMI Watchdog koordináció)
_STOP_LOCK = threading.Lock()
_STOP_HANDLED = False
STOP_EVENT = threading.Event()
COMPLETED_CYCLES = 0
STATE_FILE_PATH = None
LOCK_FILE_PATH = None
_WIN_CTRL_HANDLER_REF = None
_WIN_WNDPROC_REF = None


def _write_runtime_state():
    """Frissíti a futási állapotfájlt, hogy kényszerített kilövésnél a Watchdog is tudja a körszámot."""
    if not STATE_FILE_PATH:
        return
    try:
        os.makedirs(RUNTIME_DIR, exist_ok=True)
        tmp_path = STATE_FILE_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "completed_cycles": COMPLETED_CYCLES}, f)
        os.replace(tmp_path, STATE_FILE_PATH)
    except Exception:
        pass


def _read_completed_cycles_from_state(state_file):
    try:
        if state_file and os.path.exists(state_file):
            with open(state_file, "r", encoding="utf-8") as f:
                return int(json.load(f).get("completed_cycles", 0))
    except Exception:
        pass
    return COMPLETED_CYCLES


def _is_lock_done(lock_file):
    try:
        if lock_file and os.path.exists(lock_file):
            with open(lock_file, "r", encoding="utf-8") as f:
                return f.read().strip() == "DONE"
    except Exception:
        pass
    return False


def _cleanup_runtime_files(state_file, lock_file):
    for p in (state_file, (state_file + ".tmp") if state_file else None, lock_file):
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except Exception:
            pass


def claim_and_send_stop(state_file, lock_file, reason="leállítás", allow_takeover=False):
    """
    Kétfázisú (SENDING -> DONE) zárolással elküldi a leállási értesítést.
    - Ha a fő folyamat már elküldte (DONE), a Watchdog nem küldi el újra.
    - Ha a Feladatütemező TerminateJobObject-tel kilőtte a fő folyamatot (nincs lock vagy csak SENDING maradt),
      a Watchdog átveszi és garantáltan elküldi!
    """
    if _is_lock_done(lock_file):
        return False

    if lock_file:
        os.makedirs(os.path.dirname(lock_file), exist_ok=True)
        if not allow_takeover:
            try:
                fd = os.open(lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, b"SENDING")
                os.close(fd)
            except FileExistsError:
                return False
        else:
            if _is_lock_done(lock_file):
                return False
            try:
                with open(lock_file, "w", encoding="utf-8") as f:
                    f.write("SENDING")
            except Exception:
                pass

    cycles = _read_completed_cycles_from_state(state_file)
    stop_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_event(f"Árfigyelő leállás észlelve ({reason}), értesítés küldése...")

    sent = send_status_notification(
        title="Epic Árfigyelő - Leállt",
        message=(
            f"Az Epic Games Store HUF árfigyelő leállt ({reason}).\n"
            f"Időpont: {stop_time}\n"
            f"Befejezett körök: {cycles}"
        ),
        priority=3,
        tags=["octagonal_sign"],
        timeout=4,
    )

    if sent and lock_file:
        try:
            with open(lock_file, "w", encoding="utf-8") as f:
                f.write("DONE")
        except Exception:
            pass
    return sent


def notify_shutdown_once(reason="leállítás"):
    """A fő folyamaton belüli egyszeri leállási értesítés."""
    global _STOP_HANDLED
    with _STOP_LOCK:
        if _STOP_HANDLED:
            return
        _STOP_HANDLED = True

    STOP_EVENT.set()
    claim_and_send_stop(STATE_FILE_PATH, LOCK_FILE_PATH, reason=reason, allow_takeover=False)


def _setup_windows_shutdown_hooks(on_shutdown_callback, shutdown_priority=0x3FF):
    """
    Windows leállás / újraindítás / kijelentkezés és konzolbezárás elkapása:
    - SetProcessShutdownParameters(0x3FF): a Windows legelsőként értesíti a folyamatot újraindításkor,
      még mielőtt a hálózatot vagy a hátteret lekapcsolná!
    - ShutdownBlockReasonCreate: megkéri a Windowst, hogy várja meg azt a ~0.3 mp-et, amíg kimegy az ntfy üzenet.
    """
    global _WIN_CTRL_HANDLER_REF, _WIN_WNDPROC_REF
    if sys.platform != "win32":
        return

    import ctypes
    from ctypes import wintypes

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    CONSOLE_HANDLER = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    WM_DESTROY = 0x0002
    WM_CLOSE = 0x0010
    WM_QUERYENDSESSION = 0x0011
    WM_ENDSESSION = 0x0016
    WS_OVERLAPPEDWINDOW = 0x00CF0000

    CTRL_EVENT_NAMES = {
        0: "Ctrl + C",
        1: "Ctrl + Break",
        2: "terminál bezárása",
        5: "felhasználó kijelentkezés",
        6: "Windows leállítás / újraindítás",
    }

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HCURSOR),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    kernel32.SetProcessShutdownParameters.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.SetProcessShutdownParameters.restype = wintypes.BOOL
    kernel32.SetProcessShutdownParameters(shutdown_priority, 0)

    user32.ShutdownBlockReasonCreate.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
    user32.ShutdownBlockReasonCreate.restype = wintypes.BOOL
    user32.ShutdownBlockReasonDestroy.argtypes = [wintypes.HWND]
    user32.ShutdownBlockReasonDestroy.restype = wintypes.BOOL

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.PostQuitMessage.argtypes = [ctypes.c_int]

    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.SetConsoleCtrlHandler.argtypes = [CONSOLE_HANDLER, wintypes.BOOL]
    kernel32.SetConsoleCtrlHandler.restype = wintypes.BOOL

    @CONSOLE_HANDLER
    def _console_ctrl_handler(ctrl_type):
        reason = CTRL_EVENT_NAMES.get(ctrl_type, f"Windows jelzés ({ctrl_type})")
        on_shutdown_callback(reason)
        os._exit(0)
        return True

    _WIN_CTRL_HANDLER_REF = _console_ctrl_handler
    kernel32.SetConsoleCtrlHandler(_WIN_CTRL_HANDLER_REF, True)

    @WNDPROC
    def _wnd_proc(hwnd, msg, wparam, lparam):
        if msg == WM_CLOSE:
            on_shutdown_callback("ablak / folyamat bezárása")
            user32.PostQuitMessage(0)
            os._exit(0)
            return 0
        if msg == WM_QUERYENDSESSION:
            user32.ShutdownBlockReasonCreate(hwnd, "Epic Arfigyelo leallasi ertesites kuldese...")
            try:
                on_shutdown_callback("Windows leállítás / újraindítás")
            finally:
                user32.ShutdownBlockReasonDestroy(hwnd)
            return 1
        if msg == WM_ENDSESSION and wparam:
            on_shutdown_callback("Windows leállítás / újraindítás")
            os._exit(0)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    _WIN_WNDPROC_REF = _wnd_proc

    def _message_pump():
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = _WIN_WNDPROC_REF
        wc.hInstance = hinst
        wc.lpszClassName = f"EpicWatcherHiddenListener_{os.getpid()}"
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            0, wc.lpszClassName, "EpicWatcherShutdownListener", WS_OVERLAPPEDWINDOW,
            0, 0, 0, 0, None, None, hinst, None
        )
        if not hwnd:
            return

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    threading.Thread(target=_message_pump, name="WinShutdownListener", daemon=True).start()


def _spawn_external_watchdog(target_pid, state_file, lock_file):
    """
    Elindít egy pehelykönnyű (0% CPU) őrszem folyamatot WMI-n keresztül a Feladatütemező Job Object-jén KÍVÜL.
    Amikor a Feladatütemezőben a 'Befejezés' (End) gomb azonnal kilövi a pythonw.exe-t (TerminateJobObject),
    ez a külső őrszem életben marad, ezredmásodperc alatt érzékeli a leállást, elküldi az ntfy értesítést, majd kilép.
    """
    if sys.platform != "win32":
        return

    exe_dir = os.path.dirname(sys.executable)
    pythonw_candidate = os.path.join(exe_dir, "pythonw.exe")
    python_bin = pythonw_candidate if os.path.exists(pythonw_candidate) else sys.executable
    script_path = os.path.abspath(__file__)

    cmd_line = f'"{python_bin}" "{script_path}" --watchdog {target_pid} "{state_file}" "{lock_file}"'
    escaped_cmd = cmd_line.replace("'", "''")
    ps_cmd = (
        f"Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
        f"-Arguments @{{ CommandLine = '{escaped_cmd}' }} | Out-Null"
    )

    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            timeout=10,
            check=True,
        )
        log_event(f"Külső WMI Watchdog elindítva (figyelt PID: {target_pid}).")
    except Exception as e:
        log_event(f"[FIGYELEM] WMI Watchdog indítása sikertelen, tartalék subprocess indítás: {e}")
        try:
            subprocess.Popen(
                [python_bin, script_path, "--watchdog", str(target_pid), state_file, lock_file],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | 0x00000008,
                close_fds=True,
            )
        except Exception as e2:
            log_event(f"[HIBA] Tartalék Watchdog sem indult el: {e2}")


def run_watchdog_mode(target_pid, state_file, lock_file):
    """
    0% CPU-s külső őrszem mód: kernel-szinten (WaitForSingleObject) várja a fő folyamat végét.
    Ha a fő folyamatot a Feladatütemező 'Befejezés' gombja, a Feladatkezelő vagy a Windows újraindítás állítja le,
    azonnal elküldi a leállási ntfy üzenetet, kitakarítja az ideiglenes fájlt, majd kilép.
    """
    import ctypes
    from ctypes import wintypes

    def _watchdog_on_os_shutdown(reason):
        claim_and_send_stop(state_file, lock_file, reason=reason, allow_takeover=False)
        _cleanup_runtime_files(state_file, lock_file)

    _setup_windows_shutdown_hooks(_watchdog_on_os_shutdown, shutdown_priority=0x3FE)

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    SYNCHRONIZE = 0x00100000
    INFINITE = 0xFFFFFFFF

    h_proc = kernel32.OpenProcess(SYNCHRONIZE, False, target_pid)
    if h_proc:
        kernel32.WaitForSingleObject(h_proc, INFINITE)
        kernel32.CloseHandle(h_proc)

    # Ha a fő folyamat nem tudta befejezni a küldést (pl. Feladatütemező kényszerített leállítás), elküldjük most!
    if not _is_lock_done(lock_file):
        claim_and_send_stop(
            state_file,
            lock_file,
            reason="Feladatütemező / folyamat leállítva",
            allow_takeover=True,
        )

    _cleanup_runtime_files(state_file, lock_file)


def _handle_stop_signal(signum, frame):
    raise SystemExit(f"Signal {signum}")


def run_monitor():
    global COMPLETED_CYCLES, STATE_FILE_PATH, LOCK_FILE_PATH, _STOP_HANDLED

    init_mongodb()

    os.makedirs(RUNTIME_DIR, exist_ok=True)
    run_id = f"{os.getpid()}_{int(time.time())}"
    STATE_FILE_PATH = os.path.join(RUNTIME_DIR, f"state_{run_id}.json")
    LOCK_FILE_PATH = os.path.join(RUNTIME_DIR, f"sent_{run_id}.lock")
    _write_runtime_state()

    signal.signal(signal.SIGTERM, _handle_stop_signal)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _handle_stop_signal)
    _setup_windows_shutdown_hooks(notify_shutdown_once, shutdown_priority=0x3FF)
    _spawn_external_watchdog(os.getpid(), STATE_FILE_PATH, LOCK_FILE_PATH)

    start_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_event("Epic Games Store HUF Árfigyelő elindult! (Leállítás: Ctrl + C vagy Feladatütemező)")
    send_status_notification(
        title="Epic Árfigyelő - Elindult",
        message=f"Elindult az Epic Games Store HUF árfigyelő!\nIdőpont: {start_time}",
        priority=3,
        tags=["white_check_mark", "rocket"]
    )

    cycle = 0

    try:
        while not STOP_EVENT.is_set():
            cycle += 1
            local_time = datetime.now().strftime("%H:%M:%S")
            try:
                unique_items, req_count, kw_list = collect_cycle_items(cycle)
                if STOP_EVENT.is_set():
                    break
                count = check_for_price_errors(unique_items)
                COMPLETED_CYCLES += 1
                _write_runtime_state()
                kw_str = ", ".join(kw_list)
                print(
                    f"[{local_time}] #{cycle}. kör kész ({req_count} API kérés, extra: {kw_str}) "
                    f"-> {count} egyedi fizetős HUF tétel ellenőrizve."
                )

            except Exception as e:
                log_event(f"[HIBA] Váratlan hiba a ciklusban: {e}")

            sleep_seconds = random.randint(75, 105)
            STOP_EVENT.wait(sleep_seconds)

        notify_shutdown_once("leállítás")

    except (KeyboardInterrupt, SystemExit):
        notify_shutdown_once("kézi leállítás")
    except Exception as e:
        stop_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_event(f"[KRITIKUS HIBA] Árfigyelő leállt: {e}")
        with _STOP_LOCK:
            _STOP_HANDLED = True
        if LOCK_FILE_PATH:
            try:
                with open(LOCK_FILE_PATH, "w", encoding="utf-8") as f:
                    f.write("DONE")
            except Exception:
                pass
        send_status_notification(
            title="Epic Árfigyelő - Hiba miatt leállt",
            message=(
                f"Az Epic Games Store HUF árfigyelő váratlan hiba miatt leállt!\n"
                f"Hiba: {e}\n"
                f"Időpont: {stop_time}"
            ),
            priority=4,
            tags=["warning", "octagonal_sign"],
            timeout=4,
        )
        raise


if __name__ == "__main__":
    if len(sys.argv) >= 5 and sys.argv[1] == "--watchdog":
        run_watchdog_mode(int(sys.argv[2]), sys.argv[3], sys.argv[4])
    else:
        run_monitor()