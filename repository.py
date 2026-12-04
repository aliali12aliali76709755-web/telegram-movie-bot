import json
import re
import time
from datetime import datetime
import database
import admin_service
import security_service


def _now_str() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 1. SESSION REVOCATION & USER BLOCK STATUS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def revoke_session_jti(jti: str, user_id: int, expires_at: int):
    if not jti:
        return
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            mdb["revoked_sessions"].update_one(
                {"jti": jti},
                {"$set": {"jti": jti, "user_id": int(user_id), "revoked_at": _now_str(), "expires_at": int(expires_at)}},
                upsert=True,
            )
        except Exception:
            pass
    try:
        conn = database.get_connection()
        conn.execute(
            "INSERT OR IGNORE INTO revoked_sessions (jti, user_id, expires_at) VALUES (?, ?, ?)",
            (jti, int(user_id), int(expires_at)),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def is_session_revoked(jti: str) -> bool:
    if not jti:
        return True
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            if mdb["revoked_sessions"].find_one({"jti": jti}, {"_id": 1}):
                return True
        except Exception:
            pass
    try:
        conn = database.get_connection()
        row = conn.execute("SELECT 1 FROM revoked_sessions WHERE jti = ?", (jti,)).fetchone()
        conn.close()
        return row is not None
    except Exception:
        return False


def is_user_blocked(user_id: int) -> bool:
    uid = int(user_id)
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            doc = mdb["bot_users"].find_one({"user_id": uid}, {"is_blocked": 1})
            if doc:
                return int(doc.get("is_blocked", 0)) == 1
        except Exception:
            pass
    try:
        conn = database.get_connection()
        row = conn.execute("SELECT is_blocked FROM bot_users WHERE user_id = ?", (uid,)).fetchone()
        conn.close()
        return bool(row and int(row["is_blocked"] or 0) == 1)
    except Exception:
        return False


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 2. RBAC ROLES & AUDIT LOGS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def get_user_role(user_id: int) -> str:
    uid = int(user_id)
    if uid in admin_service.ADMIN_IDS:
        # Check if an explicit override exists; default configured owners remain 'owner'
        mdb = database.get_mongo_db()
        if mdb is not None:
            try:
                doc = mdb["admin_roles"].find_one({"user_id": uid}, {"role": 1})
                if doc and doc.get("role") in security_service.VALID_ROLES:
                    return doc["role"]
            except Exception:
                pass
        try:
            conn = database.get_connection()
            row = conn.execute("SELECT role FROM admin_roles WHERE user_id = ?", (uid,)).fetchone()
            conn.close()
            if row and row["role"] in security_service.VALID_ROLES:
                return row["role"]
        except Exception:
            pass
        return "owner"

    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            doc = mdb["admin_roles"].find_one({"user_id": uid}, {"role": 1})
            if doc and doc.get("role") in security_service.VALID_ROLES:
                return doc["role"]
        except Exception:
            pass
    try:
        conn = database.get_connection()
        row = conn.execute("SELECT role FROM admin_roles WHERE user_id = ?", (uid,)).fetchone()
        conn.close()
        if row and row["role"] in security_service.VALID_ROLES:
            return row["role"]
    except Exception:
        pass
    return "user"


def set_user_role(actor_id: int, target_user_id: int, role: str) -> bool:
    if role not in security_service.VALID_ROLES:
        return False
    uid = int(target_user_id)
    now_s = _now_str()
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            mdb["admin_roles"].update_one(
                {"user_id": uid},
                {"$set": {"user_id": uid, "role": role, "granted_by": int(actor_id), "created_at": now_s}},
                upsert=True,
            )
        except Exception:
            pass
    conn = database.get_connection()
    conn.execute(
        """
        INSERT INTO admin_roles (user_id, role, granted_by, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET role = excluded.role, granted_by = excluded.granted_by
        """,
        (uid, role, int(actor_id), now_s),
    )
    conn.commit()
    conn.close()
    return True


def list_admin_roles() -> list:
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            docs = list(mdb["admin_roles"].find({}, {"_id": 0}).sort("created_at", -1))
            if docs:
                return docs
        except Exception:
            pass
    conn = database.get_connection()
    rows = [dict(r) for r in conn.execute("SELECT user_id, role, granted_by, created_at FROM admin_roles ORDER BY created_at DESC").fetchall()]
    conn.close()
    return rows


def log_audit(actor_id: int, actor_role: str, action: str, target_type: str = "", target_id: str = "", details: dict | str = None):
    det_str = json.dumps(details, ensure_ascii=False) if isinstance(details, dict) else str(details or "")
    det_str = security_service.mask_secret(det_str)[:1000]
    now_s = _now_str()
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            mdb["audit_logs"].insert_one({
                "actor_id": int(actor_id),
                "actor_role": actor_role,
                "action": action,
                "target_type": target_type,
                "target_id": str(target_id),
                "details": det_str,
                "created_at": now_s,
            })
        except Exception:
            pass
    try:
        conn = database.get_connection()
        conn.execute(
            "INSERT INTO audit_logs (actor_id, actor_role, action, target_type, target_id, details, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (int(actor_id), actor_role, action, target_type, str(target_id), det_str, now_s),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def get_audit_logs(page: int = 1, limit: int = 30) -> dict:
    offset = max(0, (page - 1) * limit)
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            col = mdb["audit_logs"]
            total = col.count_documents({})
            docs = list(col.find({}, {"_id": 0}).sort("created_at", -1).skip(offset).limit(limit))
            return {"items": docs, "total": total, "page": page, "limit": limit}
        except Exception:
            pass
    conn = database.get_connection()
    total = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
    rows = [dict(r) for r in conn.execute(
        "SELECT id, actor_id, actor_role, action, target_type, target_id, details, created_at FROM audit_logs ORDER BY id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()]
    conn.close()
    return {"items": rows, "total": total, "page": page, "limit": limit}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 3. USER PREFERENCES & GDPR DATA DELETION
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def get_user_preferences(user_id: int) -> dict:
    uid = int(user_id)
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            doc = mdb["user_preferences"].find_one({"user_id": uid}, {"_id": 0})
            if doc:
                return doc
        except Exception:
            pass
    conn = database.get_connection()
    row = conn.execute("SELECT user_id, language, theme, notifications_enabled, updated_at FROM user_preferences WHERE user_id = ?", (uid,)).fetchone()
    conn.close()
    if row:
        return dict(row)
    return {"user_id": uid, "language": "ar", "theme": "dark", "notifications_enabled": 1, "updated_at": None}


def update_user_preferences(user_id: int, language: str = None, theme: str = None, notifications_enabled: int = None) -> dict:
    uid = int(user_id)
    cur = get_user_preferences(uid)
    lang = language if language in ("ar", "en") else cur.get("language", "ar")
    thm = theme if theme in ("dark", "light", "telegram") else cur.get("theme", "dark")
    notif = int(bool(notifications_enabled)) if notifications_enabled is not None else int(cur.get("notifications_enabled", 1))
    now_s = _now_str()

    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            mdb["user_preferences"].update_one(
                {"user_id": uid},
                {"$set": {"user_id": uid, "language": lang, "theme": thm, "notifications_enabled": notif, "updated_at": now_s}},
                upsert=True,
            )
        except Exception:
            pass
    conn = database.get_connection()
    conn.execute(
        """
        INSERT INTO user_preferences (user_id, language, theme, notifications_enabled, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            language = excluded.language,
            theme = excluded.theme,
            notifications_enabled = excluded.notifications_enabled,
            updated_at = excluded.updated_at
        """,
        (uid, lang, thm, notif, now_s),
    )
    conn.commit()
    conn.close()
    return {"user_id": uid, "language": lang, "theme": thm, "notifications_enabled": notif, "updated_at": now_s}


def delete_all_user_data(user_id: int) -> dict:
    """Deletes personal library, preferences, watch progress/history, and search logs for user_id."""
    uid = int(user_id)
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            for cname in ("user_library", "watch_progress", "watch_history", "user_preferences", "search_logs", "notifications"):
                mdb[cname].delete_many({"user_id": uid})
        except Exception:
            pass

    conn = database.get_connection()
    with conn:
        for tbl in ("user_library", "watch_progress", "watch_history", "user_preferences", "search_logs", "notifications"):
            conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (uid,))
    conn.close()
    return {"deleted": True, "user_id": uid}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 4. USER LIBRARY (FAVORITES & WATCHLIST)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _hydrate_media_items(media_ids: list) -> dict:
    if not media_ids:
        return {}
    clean_ids = [int(mid) for mid in media_ids]
    result = {}
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            for d in mdb["media_items"].find({"id": {"$in": clean_ids}}):
                fmt = database.format_movie_for_api(d)
                if fmt:
                    result[fmt["id"]] = fmt
            return result
        except Exception:
            pass
    conn = database.get_connection()
    placeholders = ",".join("?" for _ in clean_ids)
    rows = conn.execute(
        f"""
        SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url,
               description, release_year, rating, genres, quality, file_size, duration,
               is_series, series_title, season_num, episode_num, is_transferred, target_msg_id,
               director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
        FROM media_items WHERE id IN ({placeholders})
        """,
        clean_ids,
    ).fetchall()
    conn.close()
    for r in rows:
        fmt = database.format_movie_for_api(dict(r))
        if fmt:
            result[fmt["id"]] = fmt
    return result


def get_user_library_ids(user_id: int) -> dict:
    uid = int(user_id)
    favs, wl = [], []
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            for d in mdb["user_library"].find({"user_id": uid}).sort("created_at", -1):
                if d.get("list_type") == "favorite":
                    favs.append(int(d["media_id"]))
                elif d.get("list_type") == "watchlist":
                    wl.append(int(d["media_id"]))
            return {"favorites": favs, "watchlist": wl}
        except Exception:
            pass
    conn = database.get_connection()
    rows = conn.execute(
        "SELECT media_id, list_type FROM user_library WHERE user_id = ? ORDER BY created_at DESC",
        (uid,),
    ).fetchall()
    conn.close()
    for r in rows:
        if r["list_type"] == "favorite":
            favs.append(int(r["media_id"]))
        elif r["list_type"] == "watchlist":
            wl.append(int(r["media_id"]))
    return {"favorites": favs, "watchlist": wl}


def get_user_library(user_id: int, list_type: str = "favorite", page: int = 1, limit: int = 24) -> dict:
    if list_type not in ("favorite", "watchlist"):
        list_type = "favorite"
    uid = int(user_id)
    offset = max(0, (page - 1) * limit)
    ordered_ids = []
    total = 0

    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            col = mdb["user_library"]
            total = col.count_documents({"user_id": uid, "list_type": list_type})
            ordered_ids = [
                int(d["media_id"])
                for d in col.find({"user_id": uid, "list_type": list_type}).sort("created_at", -1).skip(offset).limit(limit)
            ]
            hydrated = _hydrate_media_items(ordered_ids)
            items = [hydrated[mid] for mid in ordered_ids if mid in hydrated]
            return {"items": items, "total": total, "page": page, "limit": limit}
        except Exception:
            ordered_ids = []

    conn = database.get_connection()
    total = conn.execute(
        "SELECT COUNT(*) FROM user_library WHERE user_id = ? AND list_type = ?",
        (uid, list_type),
    ).fetchone()[0]
    rows = conn.execute(
        "SELECT media_id FROM user_library WHERE user_id = ? AND list_type = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
        (uid, list_type, limit, offset),
    ).fetchall()
    conn.close()
    ordered_ids = [int(r["media_id"]) for r in rows]

    hydrated = _hydrate_media_items(ordered_ids)
    items = [hydrated[mid] for mid in ordered_ids if mid in hydrated]
    return {"items": items, "total": total, "page": page, "limit": limit}


def toggle_library_item(user_id: int, media_id: int, list_type: str = "favorite") -> dict:
    if list_type not in ("favorite", "watchlist"):
        raise ValueError("Invalid list_type")
    uid = int(user_id)
    mid = int(media_id)
    now_s = _now_str()
    added = False

    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            col = mdb["user_library"]
            existing = col.find_one({"user_id": uid, "media_id": mid, "list_type": list_type})
            if existing:
                col.delete_one({"_id": existing["_id"]})
                added = False
            else:
                col.insert_one({"user_id": uid, "media_id": mid, "list_type": list_type, "created_at": now_s})
                added = True
        except Exception:
            pass

    conn = database.get_connection()
    with conn:
        row = conn.execute(
            "SELECT id FROM user_library WHERE user_id = ? AND media_id = ? AND list_type = ?",
            (uid, mid, list_type),
        ).fetchone()
        if row:
            conn.execute("DELETE FROM user_library WHERE id = ?", (row["id"],))
            added = False
        else:
            conn.execute(
                "INSERT INTO user_library (user_id, media_id, list_type, created_at) VALUES (?, ?, ?, ?)",
                (uid, mid, list_type, now_s),
            )
            added = True
    conn.close()
    return {"media_id": mid, "list_type": list_type, "active": added}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 5. WATCH PROGRESS (CONTINUE WATCHING) & WATCH HISTORY
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def save_watch_progress(user_id: int, media_id: int, position_sec: float, duration_sec: float) -> dict:
    uid = int(user_id)
    mid = int(media_id)
    pos = max(0.0, float(position_sec or 0.0))
    dur = max(0.0, float(duration_sec or 0.0))
    completed = 1 if (dur > 30 and pos >= dur * 0.93) else 0
    now_s = _now_str()

    item = database.get_movie_by_id(mid)
    series_title = item.get("series_title") if item else None
    season_num = item.get("season_num", 1) if item else 1
    episode_num = item.get("episode_num", 0) if item else 0

    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            mdb["watch_progress"].update_one(
                {"user_id": uid, "media_id": mid},
                {
                    "$set": {
                        "user_id": uid,
                        "media_id": mid,
                        "series_title": series_title,
                        "season_num": season_num,
                        "episode_num": episode_num,
                        "position_sec": pos,
                        "duration_sec": dur,
                        "completed": completed,
                        "updated_at": now_s,
                    }
                },
                upsert=True,
            )
            if pos >= 5:
                mdb["watch_history"].update_one(
                    {"user_id": uid, "media_id": mid},
                    {"$set": {"user_id": uid, "media_id": mid, "series_title": series_title, "position_sec": pos, "watched_at": now_s}},
                    upsert=True,
                )
        except Exception:
            pass

    conn = database.get_connection()
    with conn:
        conn.execute(
            """
            INSERT INTO watch_progress (user_id, media_id, series_title, season_num, episode_num, position_sec, duration_sec, completed, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, media_id) DO UPDATE SET
                position_sec = excluded.position_sec,
                duration_sec = excluded.duration_sec,
                completed = excluded.completed,
                updated_at = excluded.updated_at
            """,
            (uid, mid, series_title, season_num, episode_num, pos, dur, completed, now_s),
        )
        if pos >= 5:
            existing_hist = conn.execute(
                "SELECT id FROM watch_history WHERE user_id = ? AND media_id = ?",
                (uid, mid),
            ).fetchone()
            if existing_hist:
                conn.execute(
                    "UPDATE watch_history SET position_sec = ?, watched_at = ? WHERE id = ?",
                    (pos, now_s, existing_hist["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO watch_history (user_id, media_id, series_title, position_sec, watched_at) VALUES (?, ?, ?, ?, ?)",
                    (uid, mid, series_title, pos, now_s),
                )
    conn.close()
    return {"media_id": mid, "position_sec": pos, "duration_sec": dur, "completed": completed}


def get_continue_watching(user_id: int, limit: int = 16) -> list:
    uid = int(user_id)
    progress_rows = []
    mdb = database.get_mongo_db()
    mongo_ok = False
    if mdb is not None:
        try:
            progress_rows = list(
                mdb["watch_progress"]
                .find({"user_id": uid, "completed": 0, "position_sec": {"$gte": 5}}, {"_id": 0})
                .sort("updated_at", -1)
                .limit(limit)
            )
            mongo_ok = True
        except Exception:
            progress_rows = []
    if not mongo_ok:
        conn = database.get_connection()
        progress_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT media_id, position_sec, duration_sec, completed, updated_at FROM watch_progress WHERE user_id = ? AND completed = 0 AND position_sec >= 5 ORDER BY updated_at DESC LIMIT ?",
                (uid, limit),
            ).fetchall()
        ]
        conn.close()

    hydrated = _hydrate_media_items([r["media_id"] for r in progress_rows])
    items = []
    for r in progress_rows:
        m = hydrated.get(int(r["media_id"]))
        if m:
            m_copy = dict(m)
            m_copy["position_sec"] = r.get("position_sec", 0)
            m_copy["progress_duration_sec"] = r.get("duration_sec", 0)
            m_copy["progress_pct"] = (
                min(99, round((r["position_sec"] / r["duration_sec"]) * 100, 1))
                if r.get("duration_sec") and r["duration_sec"] > 0
                else 0
            )
            items.append(m_copy)
    return items


def get_item_progress(user_id: int, media_id: int) -> dict | None:
    uid = int(user_id)
    mid = int(media_id)
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            doc = mdb["watch_progress"].find_one({"user_id": uid, "media_id": mid}, {"_id": 0})
            if doc:
                return doc
        except Exception:
            pass
    conn = database.get_connection()
    row = conn.execute(
        "SELECT media_id, position_sec, duration_sec, completed, updated_at FROM watch_progress WHERE user_id = ? AND media_id = ?",
        (uid, mid),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_series_progress_map(user_id: int, series_title: str) -> dict:
    if not user_id or not series_title:
        return {}
    uid = int(user_id)
    out = {}
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            for d in mdb["watch_progress"].find({"user_id": uid, "series_title": series_title}, {"_id": 0}):
                out[int(d["media_id"])] = {
                    "position_sec": d.get("position_sec", 0),
                    "duration_sec": d.get("duration_sec", 0),
                    "completed": d.get("completed", 0),
                }
            return out
        except Exception:
            pass
    conn = database.get_connection()
    rows = conn.execute(
        "SELECT media_id, position_sec, duration_sec, completed FROM watch_progress WHERE user_id = ? AND series_title = ?",
        (uid, series_title),
    ).fetchall()
    conn.close()
    for r in rows:
        out[int(r["media_id"])] = {
            "position_sec": r["position_sec"],
            "duration_sec": r["duration_sec"],
            "completed": r["completed"],
        }
    return out


def get_watch_history(user_id: int, page: int = 1, limit: int = 24) -> dict:
    uid = int(user_id)
    offset = max(0, (page - 1) * limit)
    hist_rows = []
    total = 0

    mdb = database.get_mongo_db()
    mongo_ok = False
    if mdb is not None:
        try:
            col = mdb["watch_history"]
            total = col.count_documents({"user_id": uid})
            hist_rows = list(col.find({"user_id": uid}, {"_id": 0}).sort("watched_at", -1).skip(offset).limit(limit))
            mongo_ok = True
        except Exception:
            hist_rows = []

    if not mongo_ok:
        conn = database.get_connection()
        total = conn.execute("SELECT COUNT(*) FROM watch_history WHERE user_id = ?", (uid,)).fetchone()[0]
        hist_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT media_id, position_sec, watched_at FROM watch_history WHERE user_id = ? ORDER BY watched_at DESC LIMIT ? OFFSET ?",
                (uid, limit, offset),
            ).fetchall()
        ]
        conn.close()

    hydrated = _hydrate_media_items([r["media_id"] for r in hist_rows])
    items = []
    for r in hist_rows:
        m = hydrated.get(int(r["media_id"]))
        if m:
            m_copy = dict(m)
            m_copy["position_sec"] = r.get("position_sec", 0)
            m_copy["watched_at"] = r.get("watched_at")
            items.append(m_copy)
    return {"items": items, "total": total, "page": page, "limit": limit}


def delete_watch_history_item(user_id: int, media_id: int):
    uid = int(user_id)
    mid = int(media_id)
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            mdb["watch_history"].delete_many({"user_id": uid, "media_id": mid})
            mdb["watch_progress"].delete_many({"user_id": uid, "media_id": mid})
        except Exception:
            pass
    conn = database.get_connection()
    with conn:
        conn.execute("DELETE FROM watch_history WHERE user_id = ? AND media_id = ?", (uid, mid))
        conn.execute("DELETE FROM watch_progress WHERE user_id = ? AND media_id = ?", (uid, mid))
    conn.close()


def clear_watch_history(user_id: int):
    uid = int(user_id)
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            mdb["watch_history"].delete_many({"user_id": uid})
            mdb["watch_progress"].delete_many({"user_id": uid})
        except Exception:
            pass
    conn = database.get_connection()
    with conn:
        conn.execute("DELETE FROM watch_history WHERE user_id = ?", (uid,))
        conn.execute("DELETE FROM watch_progress WHERE user_id = ?", (uid,))
    conn.close()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 6. NOTIFICATIONS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def create_notification(title: str, message: str, user_id: int = None, media_id: int = None) -> dict:
    now_s = _now_str()
    doc = {
        "user_id": int(user_id) if user_id is not None else None,
        "media_id": int(media_id) if media_id is not None else None,
        "title": security_service.sanitize_text(title, 120),
        "message": security_service.sanitize_text(message, 500),
        "is_read": 0,
        "created_at": now_s,
    }
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            mdb["notifications"].insert_one(dict(doc))
        except Exception:
            pass
    conn = database.get_connection()
    cur = conn.execute(
        "INSERT INTO notifications (user_id, media_id, title, message, is_read, created_at) VALUES (?, ?, ?, ?, 0, ?)",
        (doc["user_id"], doc["media_id"], doc["title"], doc["message"], now_s),
    )
    doc["id"] = cur.lastrowid
    conn.commit()
    conn.close()
    return doc


def get_user_notifications(user_id: int, limit: int = 20) -> list:
    uid = int(user_id)
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            docs = list(
                mdb["notifications"]
                .find({"$or": [{"user_id": uid}, {"user_id": None}]}, {"_id": 0})
                .sort("created_at", -1)
                .limit(limit)
            )
            return docs
        except Exception:
            pass
    conn = database.get_connection()
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, user_id, media_id, title, message, is_read, created_at FROM notifications WHERE user_id = ? OR user_id IS NULL ORDER BY id DESC LIMIT ?",
            (uid, limit),
        ).fetchall()
    ]
    conn.close()
    return rows


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 7. ADMIN CONTENT CRUD, USERS & INTEGRITY DIAGNOSTICS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def admin_create_media(data: dict) -> dict:
    title = security_service.sanitize_text(data.get("title") or data.get("clean_title") or "", 200)
    if not title:
        raise ValueError("Title is required")

    poster = data.get("poster_url") or ""
    if poster and not security_service.is_safe_external_url(poster):
        raise ValueError("Unsafe poster_url")
    backdrop = data.get("backdrop_url") or ""
    if backdrop and not security_service.is_safe_external_url(backdrop):
        raise ValueError("Unsafe backdrop_url")

    status = data.get("status") if data.get("status") in ("published", "draft", "archived") else "published"
    is_series = 1 if int(data.get("is_series") or 0) == 1 else 0
    is_cartoon = 1 if int(data.get("is_cartoon") or 0) == 1 else 0
    series_title = security_service.sanitize_text(data.get("series_title") or (title if is_series else ""), 200) or None
    season_num = security_service.safe_int(data.get("season_num"), 1, 1, 100)
    episode_num = security_service.safe_int(data.get("episode_num"), 0, 0, 5000)
    release_year = security_service.safe_int(data.get("release_year"), 0, 1900, 2035) or None
    rating = None
    if data.get("rating") not in (None, ""):
        rating = max(0.0, min(10.0, float(data["rating"])))
    target_msg_id = security_service.safe_int(data.get("target_msg_id"), 0, 0) or None
    channel_id = security_service.safe_int(data.get("channel_id"), database.MOVIES_CHANNEL)
    now_s = _now_str()

    # Negative source_chat_id sentinel for manual admin entries avoids collision with Telegram chats
    source_chat_id = -999999
    source_msg_id = int(time.time() * 1000) % 2_000_000_000

    # Ensure monotonic ID across MongoDB and SQLite so manual inserts never collide
    mdb = database.get_mongo_db()
    explicit_id = None
    if mdb is not None:
        try:
            top_doc = mdb["media_items"].find_one(sort=[("id", -1)], projection={"id": 1})
            conn_chk = database.get_connection()
            sq_max = conn_chk.execute("SELECT COALESCE(MAX(id), 0) FROM media_items").fetchone()[0]
            conn_chk.close()
            explicit_id = max(int((top_doc or {}).get("id") or 0), int(sq_max or 0)) + 1
        except Exception:
            explicit_id = None

    cols = [
        "is_series", "series_title", "season_num", "episode_num",
        "title", "clean_title", "arabic_title", "description", "english_description",
        "poster_url", "backdrop_url", "release_year", "rating", "genres",
        "quality", "director", "cast_json", "age_rating", "language",
        "source_chat_id", "source_msg_id", "target_msg_id", "channel_id",
        "is_cartoon", "is_transferred", "status", "updated_at",
    ]
    cast_norm = database._normalize_cast_list(data.get("cast"), data.get("cast_json"))
    cast_json_val = json.dumps(cast_norm, ensure_ascii=False) if cast_norm else ""
    en_desc_val = security_service.sanitize_text(data.get("english_description") or "", 2000)
    vals = [
        is_series,
        series_title,
        season_num,
        episode_num,
        title,
        title,
        security_service.sanitize_text(data.get("arabic_title") or "", 200),
        security_service.sanitize_text(data.get("description") or "", 2000),
        en_desc_val,
        poster,
        backdrop,
        release_year,
        rating,
        security_service.sanitize_text(data.get("genres") or "", 200),
        security_service.sanitize_text(data.get("quality") or "HD", 32),
        security_service.sanitize_text(data.get("director") or "", 120),
        cast_json_val,
        security_service.sanitize_text(data.get("age_rating") or "", 24),
        security_service.sanitize_text(data.get("language") or "", 40),
        source_chat_id,
        source_msg_id,
        target_msg_id,
        channel_id,
        is_cartoon,
        1 if target_msg_id else 0,
        status,
        now_s,
    ]
    if explicit_id:
        cols.insert(0, "id")
        vals.insert(0, explicit_id)

    conn = database.get_connection()
    with conn:
        placeholders = ", ".join("?" for _ in cols)
        cur = conn.execute(f"INSERT INTO media_items ({', '.join(cols)}) VALUES ({placeholders})", vals)
        new_id = explicit_id or cur.lastrowid
    conn.close()
    if mdb is not None:
        try:
            doc = {
                "id": new_id,
                "is_series": is_series,
                "series_title": series_title,
                "season_num": season_num,
                "episode_num": episode_num,
                "title": title,
                "clean_title": title,
                "arabic_title": security_service.sanitize_text(data.get("arabic_title") or "", 200),
                "description": security_service.sanitize_text(data.get("description") or "", 2000),
                "english_description": en_desc_val,
                "poster_url": poster,
                "backdrop_url": backdrop,
                "release_year": release_year,
                "rating": rating,
                "genres": security_service.sanitize_text(data.get("genres") or "", 200),
                "quality": security_service.sanitize_text(data.get("quality") or "HD", 32),
                "director": security_service.sanitize_text(data.get("director") or "", 120),
                "cast": cast_norm,
                "cast_json": cast_json_val,
                "age_rating": security_service.sanitize_text(data.get("age_rating") or "", 24),
                "language": security_service.sanitize_text(data.get("language") or "", 40),
                "source_chat_id": source_chat_id,
                "source_msg_id": source_msg_id,
                "target_msg_id": target_msg_id,
                "channel_id": channel_id,
                "is_cartoon": is_cartoon,
                "is_transferred": 1 if target_msg_id else 0,
                "status": status,
                "updated_at": now_s,
            }
            mdb["media_items"].replace_one({"id": new_id}, doc, upsert=True)
        except Exception:
            pass

    database.invalidate_stats_cache()
    database.refresh_catalog_cache(force=True)
    return database.get_movie_by_id(new_id)


def admin_update_media(item_id: int, data: dict) -> dict | None:
    mid = int(item_id)
    existing = database.get_movie_by_id(mid)
    if not existing:
        return None

    updates = {}
    for field, max_l in [
        ("clean_title", 200), ("title", 200), ("arabic_title", 200),
        ("description", 2000), ("english_description", 2000), ("genres", 200), ("quality", 32),
        ("director", 120), ("age_rating", 24), ("language", 40), ("series_title", 200),
    ]:
        if field in data and data[field] is not None:
            updates[field] = security_service.sanitize_text(data[field], max_l)

    if "cast" in data or "cast_json" in data:
        cast_norm = database._normalize_cast_list(data.get("cast"), data.get("cast_json"))
        updates["cast_json"] = json.dumps(cast_norm, ensure_ascii=False)

    if "clean_title" in updates and "title" not in updates:
        updates["title"] = updates["clean_title"]
    elif "title" in updates and "clean_title" not in updates:
        updates["clean_title"] = updates["title"]

    for url_field in ("poster_url", "backdrop_url"):
        if url_field in data:
            u = (data[url_field] or "").strip()
            if u and not security_service.is_safe_external_url(u):
                raise ValueError(f"Unsafe {url_field}")
            updates[url_field] = u

    if "status" in data and data["status"] in ("published", "draft", "archived"):
        updates["status"] = data["status"]
    if "release_year" in data:
        updates["release_year"] = security_service.safe_int(data["release_year"], 0, 1900, 2035) or None
    if "rating" in data:
        updates["rating"] = max(0.0, min(10.0, float(data["rating"]))) if data["rating"] not in (None, "") else None
    if "target_msg_id" in data:
        tmid = security_service.safe_int(data["target_msg_id"], 0, 0) or None
        updates["target_msg_id"] = tmid
        updates["is_transferred"] = 1 if tmid else 0
    if "is_cartoon" in data:
        updates["is_cartoon"] = 1 if int(data["is_cartoon"] or 0) == 1 else 0

    if not updates:
        return existing

    updates["updated_at"] = _now_str()

    conn = database.get_connection()
    with conn:
        cols_sql = ", ".join(f"{k} = ?" for k in updates.keys())
        conn.execute(f"UPDATE media_items SET {cols_sql} WHERE id = ?", list(updates.values()) + [mid])
    conn.close()

    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            mongo_updates = dict(updates)
            if "cast_json" in mongo_updates:
                mongo_updates["cast"] = database._normalize_cast_list(None, mongo_updates["cast_json"])
            mdb["media_items"].update_one({"id": mid}, {"$set": mongo_updates})
        except Exception:
            pass

    database.invalidate_stats_cache()
    database.refresh_catalog_cache(force=True)
    return database.get_movie_by_id(mid)


def admin_delete_media(item_id: int, force: bool = False) -> tuple[bool, str]:
    mid = int(item_id)
    existing = database.get_movie_by_id(mid)
    if not existing:
        return False, "NOT_FOUND"

    # Guard against deleting media referenced by watch_progress/watch_history unless forced
    has_watch_refs = False
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            if (
                mdb["watch_progress"].count_documents({"media_id": mid}, limit=1) > 0
                or mdb["watch_history"].count_documents({"media_id": mid}, limit=1) > 0
            ):
                has_watch_refs = True
        except Exception:
            pass

    conn = database.get_connection()
    if not has_watch_refs:
        p_cnt = conn.execute("SELECT COUNT(*) FROM watch_progress WHERE media_id = ?", (mid,)).fetchone()[0]
        h_cnt = conn.execute("SELECT COUNT(*) FROM watch_history WHERE media_id = ?", (mid,)).fetchone()[0]
        if p_cnt > 0 or h_cnt > 0:
            has_watch_refs = True

    if has_watch_refs and not force:
        conn.close()
        return False, "HAS_WATCH_DATA"

    with conn:
        if force:
            conn.execute("DELETE FROM watch_progress WHERE media_id = ?", (mid,))
            conn.execute("DELETE FROM watch_history WHERE media_id = ?", (mid,))
            conn.execute("DELETE FROM user_library WHERE media_id = ?", (mid,))
        conn.execute("DELETE FROM media_items WHERE id = ?", (mid,))
    conn.close()

    if mdb is not None:
        try:
            if force:
                mdb["watch_progress"].delete_many({"media_id": mid})
                mdb["watch_history"].delete_many({"media_id": mid})
                mdb["user_library"].delete_many({"media_id": mid})
            mdb["media_items"].delete_one({"id": mid})
        except Exception:
            pass

    database.invalidate_stats_cache()
    database.refresh_catalog_cache(force=True)
    return True, "DELETED"


def admin_list_users(page: int = 1, limit: int = 25, query: str = None) -> dict:
    offset = max(0, (page - 1) * limit)
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            filt = {}
            if query and query.strip():
                q = query.strip()
                if q.isdigit():
                    filt = {"user_id": int(q)}
                else:
                    escaped_q = re.escape(q)
                    filt = {"$or": [
                        {"username": {"$regex": escaped_q, "$options": "i"}},
                        {"first_name": {"$regex": escaped_q, "$options": "i"}},
                    ]}
            col = mdb["bot_users"]
            total = col.count_documents(filt)
            docs = list(col.find(filt, {"_id": 0}).sort("last_seen", -1).skip(offset).limit(limit))
            roles_map = {r["user_id"]: r["role"] for r in list_admin_roles()}
            for d in docs:
                uid = d.get("user_id")
                d["role"] = roles_map.get(uid) or ("owner" if uid in admin_service.ADMIN_IDS else "user")
            return {"items": docs, "total": total, "page": page, "limit": limit}
        except Exception:
            pass

    conn = database.get_connection()
    cond = ""
    params = []
    if query and query.strip():
        q = query.strip()
        if q.isdigit():
            cond = "WHERE user_id = ?"
            params.append(int(q))
        else:
            cond = "WHERE username LIKE ? OR first_name LIKE ?"
            params.extend([f"%{q}%", f"%{q}%"])
    total = conn.execute(f"SELECT COUNT(*) FROM bot_users {cond}", params).fetchone()[0]
    rows = [
        dict(r)
        for r in conn.execute(
            f"SELECT user_id, username, first_name, last_name, first_seen, last_seen, is_subscribed, is_blocked, has_interacted FROM bot_users {cond} ORDER BY last_seen DESC LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
    ]
    conn.close()
    roles_map = {r["user_id"]: r["role"] for r in list_admin_roles()}
    for r in rows:
        uid = r.get("user_id")
        r["role"] = roles_map.get(uid) or ("owner" if uid in admin_service.ADMIN_IDS else "user")
    return {"items": rows, "total": total, "page": page, "limit": limit}


def admin_get_integrity_report() -> dict:
    """Computes real data integrity counts from active DB (MongoDB primary, SQLite fallback)."""
    mdb = database.get_mongo_db()
    if mdb is not None:
        try:
            col = mdb["media_items"]
            total = col.count_documents({}, maxTimeMS=4000)
            missing_poster = col.count_documents(
                {"$or": [{"poster_url": {"$exists": False}}, {"poster_url": None}, {"poster_url": ""}]},
                maxTimeMS=4000,
            )
            missing_desc = col.count_documents(
                {"$or": [{"description": {"$exists": False}}, {"description": None}, {"description": ""}]},
                maxTimeMS=4000,
            )
            missing_target = col.count_documents(
                {"$or": [{"target_msg_id": {"$exists": False}}, {"target_msg_id": None}, {"target_msg_id": {"$lte": 0}}]},
                maxTimeMS=4000,
            )
            drafts = col.count_documents({"status": "draft"}, maxTimeMS=4000)
            archived = col.count_documents({"status": "archived"}, maxTimeMS=4000)
            return {
                "total_items": total,
                "missing_poster": missing_poster,
                "missing_description": missing_desc,
                "missing_target_msg_id": missing_target,
                "drafts_count": drafts,
                "archived_count": archived,
                "users_overview": admin_service.get_users_overview(),
            }
        except Exception:
            pass

    conn = database.get_connection()
    total = conn.execute("SELECT COUNT(*) FROM media_items").fetchone()[0]
    missing_poster = conn.execute("SELECT COUNT(*) FROM media_items WHERE poster_url IS NULL OR poster_url = ''").fetchone()[0]
    missing_desc = conn.execute("SELECT COUNT(*) FROM media_items WHERE description IS NULL OR description = ''").fetchone()[0]
    missing_target = conn.execute("SELECT COUNT(*) FROM media_items WHERE target_msg_id IS NULL OR target_msg_id <= 0").fetchone()[0]
    drafts = conn.execute("SELECT COUNT(*) FROM media_items WHERE status = 'draft'").fetchone()[0]
    archived = conn.execute("SELECT COUNT(*) FROM media_items WHERE status = 'archived'").fetchone()[0]
    conn.close()
    return {
        "total_items": total,
        "missing_poster": missing_poster,
        "missing_description": missing_desc,
        "missing_target_msg_id": missing_target,
        "drafts_count": drafts,
        "archived_count": archived,
        "users_overview": admin_service.get_users_overview(),
    }
