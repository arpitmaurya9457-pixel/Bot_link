import aiosqlite
import json
from config import DB_FILE


async def init_db():
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )"""
        )

        await db.execute(
            """CREATE TABLE IF NOT EXISTS admins (
            user_id INTEGER PRIMARY KEY,
            can_broadcast INTEGER DEFAULT 0,
            can_manage_channels INTEGER DEFAULT 0,
            can_manage_fsub INTEGER DEFAULT 0,
            can_customize INTEGER DEFAULT 0,
            can_autopost INTEGER DEFAULT 0,
            can_backup INTEGER DEFAULT 0
        )"""
        )

        await db.execute(
            """CREATE TABLE IF NOT EXISTS channels (
            chat_id INTEGER PRIMARY KEY,
            title TEXT,
            invite_link TEXT,
            is_temp_req INTEGER DEFAULT 0,
            custom_pfp TEXT
        )"""
        )

        await db.execute(
            """CREATE TABLE IF NOT EXISTS fsub_channels (
            chat_id INTEGER PRIMARY KEY,
            title TEXT,
            invite_link TEXT,
            is_join_req INTEGER DEFAULT 0,
            button_text TEXT DEFAULT 'Join Channel'
        )"""
        )

        await db.execute(
            """CREATE TABLE IF NOT EXISTS custom_links (
            code TEXT PRIMARY KEY,
            original_url TEXT,
            created_by INTEGER
        )"""
        )

        await db.execute(
            """CREATE TABLE IF NOT EXISTS join_requests (
            chat_id INTEGER,
            user_id INTEGER,
            PRIMARY KEY (chat_id, user_id)
        )"""
        )

        await db.execute(
            """CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )"""
        )
        await db.commit()


# --- Settings ---
async def get_setting(key: str, default: str = "") -> str:
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute("SELECT value FROM settings WHERE key=?", (key,)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else default


async def set_setting(key: str, value: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value)
        )
        await db.commit()


# --- Users ---
async def add_user(user_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        await db.commit()


async def get_all_users():
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute("SELECT user_id FROM users") as cursor:
            return [row[0] for row in await cursor.fetchall()]


# --- Admins & Individual Permissions ---
async def add_admin(user_id: int, perms: dict):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """INSERT OR REPLACE INTO admins 
            (user_id, can_broadcast, can_manage_channels, can_manage_fsub, can_customize, can_autopost, can_backup)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                user_id,
                int(perms.get("broadcast", 0)),
                int(perms.get("channels", 0)),
                int(perms.get("fsub", 0)),
                int(perms.get("customize", 0)),
                int(perms.get("autopost", 0)),
                int(perms.get("backup", 0)),
            ),
        )
        await db.commit()


async def remove_admin(user_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM admins WHERE user_id=?", (user_id,))
        await db.commit()


async def has_perm(user_id: int, owner_id: int, perm_col: str) -> bool:
    if user_id == owner_id:
        return True
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
            f"SELECT {perm_col} FROM admins WHERE user_id=?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
            return bool(row and row[0] == 1)


# --- Custom Deep-Links (Link Changer) ---
async def save_custom_link(code: str, original_url: str, user_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO custom_links (code, original_url, created_by) VALUES (?, ?, ?)",
            (code, original_url, user_id),
        )
        await db.commit()


async def get_custom_link(code: str):
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute("SELECT original_url FROM custom_links WHERE code=?", (code,)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else None


# --- Channels & Auto-Post ---
async def add_channel(
    chat_id: int, title: str, invite_link: str, is_temp_req: int = 0, custom_pfp: str = None
):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO channels (chat_id, title, invite_link, is_temp_req, custom_pfp) VALUES (?, ?, ?, ?, ?)",
            (chat_id, title, invite_link, is_temp_req, custom_pfp),
        )
        await db.commit()


async def remove_channel(chat_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM channels WHERE chat_id=?", (chat_id,))
        await db.commit()


async def get_channels():
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
            "SELECT chat_id, title, invite_link, is_temp_req, custom_pfp FROM channels"
        ) as cursor:
            return await cursor.fetchall()


# --- FSub & Join Requests ---
async def add_fsub(
    chat_id: int, title: str, invite_link: str, is_join_req: int = 0, btn_text: str = "Join Channel"
):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO fsub_channels (chat_id, title, invite_link, is_join_req, button_text) VALUES (?, ?, ?, ?, ?)",
            (chat_id, title, invite_link, is_join_req, btn_text),
        )
        await db.commit()


async def remove_fsub(chat_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM fsub_channels WHERE chat_id=?", (chat_id,))
        await db.commit()


async def get_fsub_channels():
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
            "SELECT chat_id, title, invite_link, is_join_req, button_text FROM fsub_channels"
        ) as cursor:
            return await cursor.fetchall()


async def save_join_request(chat_id: int, user_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR IGNORE INTO join_requests (chat_id, user_id) VALUES (?, ?)",
            (chat_id, user_id),
        )
        await db.commit()


async def has_join_request(chat_id: int, user_id: int) -> bool:
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
            "SELECT 1 FROM join_requests WHERE chat_id=? AND user_id=?", (chat_id, user_id)
        ) as cursor:
            return bool(await cursor.fetchone())


# --- Complete Backup & Restore ---
async def export_backup() -> str:
    data = {}
    tables = [
        "users",
        "admins",
        "channels",
        "fsub_channels",
        "custom_links",
        "join_requests",
        "settings",
    ]
    async with aiosqlite.connect(DB_FILE) as db:
        for table in tables:
            async with db.execute(f"SELECT * FROM {table}") as cursor:
                cols = [d[0] for d in cursor.description]
                rows = await cursor.fetchall()
                data[table] = {"cols": cols, "rows": rows}
    return json.dumps(data, indent=2)


async def import_backup(json_str: str):
    data = json.loads(json_str)
    async with aiosqlite.connect(DB_FILE) as db:
        for table, content in data.items():
            await db.execute(f"DELETE FROM {table}")
            cols = content["cols"]
            placeholders = ",".join(["?"] * len(cols))
            col_names = ",".join(cols)
            await db.executemany(
                f"INSERT INTO {table} ({col_names}) VALUES ({placeholders})", content["rows"]
            )
        await db.commit()
