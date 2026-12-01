import os
import sqlite3

p = os.path.join(os.path.dirname(__file__), "db.sqlite3")
print("exists", os.path.exists(p), "size", os.path.getsize(p) if os.path.exists(p) else 0)
c = sqlite3.connect(p)
cur = c.cursor()
print("TABLES")
for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
    print(r[0])
print("---COUNTS---")
for t in [
    "user_user",
    "playtrace_admin_game",
    "playtrace_admin_bugreport",
    "playtrace_admin_gameownership",
    "playtrace_admin_release",
    "django_migrations",
]:
    try:
        print(t, cur.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
    except Exception as e:
        print(t, e)
print("---GAME COLS---")
print([r[1] for r in cur.execute("PRAGMA table_info(playtrace_admin_game)")])
print("---BUG COLS---")
print([r[1] for r in cur.execute("PRAGMA table_info(playtrace_admin_bugreport)")])
print("---USERS---")
try:
    print(list(cur.execute("SELECT id, username, role FROM user_user")))
except Exception as e:
    print(e)
print("---GAMES---")
try:
    print(list(cur.execute("SELECT id, title, slug, is_published FROM playtrace_admin_game")))
except Exception as e:
    print(e)
print("---MIGRATIONS---")
print(list(cur.execute("SELECT app, name FROM django_migrations ORDER BY id")))
