
import os
import uuid
import secrets
from datetime import datetime, timezone

import aiosqlite


DB_PATH = os.getenv("DB_PATH", "calendar.db")


def get_now():
    """Текущее время в UTC."""
    return datetime.now(timezone.utc).isoformat()


async def connect_db():
    """Создаёт подключение и включает проверку внешних ключей."""
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys = ON")
    return db


async def init_db():
    """Создаёт все таблицы, если их ещё нет."""
    db = await connect_db()

    try:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS companies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                invite_code TEXT NOT NULL UNIQUE,
                owner_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (owner_id)
                    REFERENCES users(telegram_id)
            );

            CREATE TABLE IF NOT EXISTS memberships (
                company_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                joined_at TEXT NOT NULL,

                PRIMARY KEY (company_id, user_id),

                FOREIGN KEY (company_id)
                    REFERENCES companies(id)
                    ON DELETE CASCADE,

                FOREIGN KEY (user_id)
                    REFERENCES users(telegram_id)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS busy_blocks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                busy_date TEXT NOT NULL,
                start_hour INTEGER,
                end_hour INTEGER,
                all_day INTEGER NOT NULL DEFAULT 0,
                batch_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,

                CHECK (all_day IN (0, 1)),

                CHECK (
                    (all_day = 1
                        AND start_hour IS NULL
                        AND end_hour IS NULL)
                    OR
                    (all_day = 0
                        AND start_hour >= 0
                        AND end_hour <= 24
                        AND start_hour < end_hour)
                ),

                FOREIGN KEY (company_id, user_id)
                    REFERENCES memberships(company_id, user_id)
                    ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_busy_company_date
                ON busy_blocks(company_id, busy_date);

            CREATE INDEX IF NOT EXISTS idx_busy_user_date
                ON busy_blocks(user_id, busy_date);

            CREATE INDEX IF NOT EXISTS idx_busy_batch
                ON busy_blocks(batch_id);

            CREATE TABLE IF NOT EXISTS meeting_proposals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id INTEGER NOT NULL,
                created_by INTEGER NOT NULL,
                title TEXT,
                meeting_date TEXT NOT NULL,
                start_hour INTEGER NOT NULL,
                end_hour INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'voting',
                created_at TEXT NOT NULL,

                CHECK (start_hour >= 0),
                CHECK (end_hour <= 24),
                CHECK (start_hour < end_hour),

                FOREIGN KEY (company_id)
                    REFERENCES companies(id)
                    ON DELETE CASCADE,

                FOREIGN KEY (created_by)
                    REFERENCES users(telegram_id)
            );

            CREATE TABLE IF NOT EXISTS meeting_votes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                proposal_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                vote TEXT NOT NULL,
                voted_at TEXT NOT NULL,

                CHECK (vote IN ('yes', 'no', 'maybe')),

                UNIQUE (proposal_id, user_id),

                FOREIGN KEY (proposal_id)
                    REFERENCES meeting_proposals(id)
                    ON DELETE CASCADE,

                FOREIGN KEY (user_id)
                    REFERENCES users(telegram_id)
                    ON DELETE CASCADE
            );
        """)

        await db.commit()
    finally:
        await db.close()


async def upsert_user(telegram_id, username=None, first_name=None):
    """Добавляет пользователя или обновляет его данные."""
    db = await connect_db()

    try:
        await db.execute("""
            INSERT INTO users (
                telegram_id, username, first_name, created_at
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name
        """, (telegram_id, username, first_name, get_now()))

        await db.commit()
    finally:
        await db.close()


async def create_company(owner_id, name):
    """Создаёт компанию и добавляет создателя в неё."""
    invite_code = secrets.token_urlsafe(8)
    db = await connect_db()

    try:
        cursor = await db.execute("""
            INSERT INTO companies (name, invite_code, owner_id, created_at)
            VALUES (?, ?, ?, ?)
        """, (name, invite_code, owner_id, get_now()))

        company_id = cursor.lastrowid

        await db.execute("""
            INSERT INTO memberships (company_id, user_id, role, joined_at)
            VALUES (?, ?, 'owner', ?)
        """, (company_id, owner_id, get_now()))

        await db.commit()

        return {
            "id": company_id,
            "name": name,
            "invite_code": invite_code
        }
    finally:
        await db.close()


async def join_company(user_id, invite_code):
    """Добавляет пользователя в компанию по коду приглашения."""
    db = await connect_db()

    try:
        cursor = await db.execute("""
            SELECT id FROM companies
            WHERE invite_code = ?
        """, (invite_code,))

        company = await cursor.fetchone()

        if company is None:
            return False

        await db.execute("""
            INSERT OR IGNORE INTO memberships (
                company_id, user_id, role, joined_at
            )
            VALUES (?, ?, 'member', ?)
        """, (company["id"], user_id, get_now()))

        await db.commit()
        return True
    finally:
        await db.close()


async def get_user_companies(user_id):
    """Возвращает все компании, в которых состоит пользователь."""
    db = await connect_db()

    try:
        cursor = await db.execute("""
            SELECT
                companies.id,
                companies.name,
                companies.invite_code,
                memberships.role
            FROM memberships
            JOIN companies
                ON companies.id = memberships.company_id
            WHERE memberships.user_id = ?
            ORDER BY companies.name
        """, (user_id,))

        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
    finally:
        await db.close()


async def get_company_members(company_id):
    """Возвращает список участников компании."""
    db = await connect_db()

    try:
        cursor = await db.execute("""
            SELECT
                users.telegram_id,
                users.username,
                users.first_name,
                memberships.role
            FROM memberships
            JOIN users
                ON users.telegram_id = memberships.user_id
            WHERE memberships.company_id = ?
            ORDER BY memberships.joined_at
        """, (company_id,))

        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
    finally:
        await db.close()


async def get_busy_blocks(company_id, busy_date):
    """Возвращает все отметки занятости компании на выбранную дату."""
    db = await connect_db()

    try:
        cursor = await db.execute("""
            SELECT
                busy_blocks.*,
                users.username,
                users.first_name
            FROM busy_blocks
            JOIN users
                ON users.telegram_id = busy_blocks.user_id
            WHERE busy_blocks.company_id = ?
              AND busy_blocks.busy_date = ?
            ORDER BY busy_blocks.user_id, busy_blocks.start_hour
        """, (company_id, busy_date))

        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
    finally:
        await db.close()


async def save_busy_blocks(user_id, busy_date, company_ids, blocks):
    """
    Полностью заменяет отметки пользователя на дату
    в указанных компаниях.

    company_ids:
        список ID компаний, куда нужно сохранить отметку.

    blocks:
        [{"start_hour": 12, "end_hour": 16}]
        или [{"all_day": True}].

    Пустой список blocks означает, что пользователь свободен
    весь день: старые отметки будут удалены.
    """
    if not company_ids:
        raise ValueError("Не выбраны компании для сохранения.")

    for block in blocks:
        if block.get("all_day"):
            continue

        start = block.get("start_hour")
        end = block.get("end_hour")

        if (
            not isinstance(start, int)
            or not isinstance(end, int)
            or start < 0
            or end > 24
            or start >= end
        ):
            raise ValueError("Некорректный временной интервал.")

    if any(block.get("all_day") for block in blocks) and len(blocks) > 1:
        raise ValueError("Отметка на весь день не может сочетаться с интервалами.")

    db = await connect_db()

    try:
        placeholders = ",".join("?" for _ in company_ids)

        cursor = await db.execute(
            f"""
            SELECT company_id
            FROM memberships
            WHERE user_id = ?
              AND company_id IN ({placeholders})
            """,
            [user_id, *company_ids]
        )

        allowed_ids = {row["company_id"] for row in await cursor.fetchall()}

        if allowed_ids != set(company_ids):
            raise ValueError(
                "Пользователь состоит не во всех выбранных компаниях."
            )

        now = get_now()
        batch_id = str(uuid.uuid4()) if blocks else None

        for company_id in company_ids:
            await db.execute("""
                DELETE FROM busy_blocks
                WHERE user_id = ?
                  AND company_id = ?
                  AND busy_date = ?
            """, (user_id, company_id, busy_date))

            for block in blocks:
                all_day = bool(block.get("all_day"))

                start_hour = None if all_day else block["start_hour"]
                end_hour = None if all_day else block["end_hour"]

                await db.execute("""
                    INSERT INTO busy_blocks (
                        company_id,
                        user_id,
                        busy_date,
                        start_hour,
                        end_hour,
                        all_day,
                        batch_id,
                        created_at,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    company_id,
                    user_id,
                    busy_date,
                    start_hour,
                    end_hour,
                    int(all_day),
                    batch_id,
                    now,
                    now
                ))

        await db.commit()
        return batch_id
    except Exception:
        await db.rollback()
        raise
    finally:
        await db.close()


async def delete_busy_blocks(user_id, busy_date, company_ids):
    """Удаляет отметки занятости в выбранных компаниях."""
    await save_busy_blocks(
        user_id=user_id,
        busy_date=busy_date,
        company_ids=company_ids,
        blocks=[]
    )


async def save_meeting_proposal(
    company_id,
    created_by,
    meeting_date,
    start_hour,
    end_hour,
    title=None
):
    """Создаёт предложение о встрече."""
    if not (0 <= start_hour < end_hour <= 24):
        raise ValueError("Некорректное время встречи.")

    db = await connect_db()

    try:
        cursor = await db.execute("""
            INSERT INTO meeting_proposals (
                company_id,
                created_by,
                title,
                meeting_date,
                start_hour,
                end_hour,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            company_id,
            created_by,
            title,
            meeting_date,
            start_hour,
            end_hour,
            get_now()
        ))

        await db.commit()
        return cursor.lastrowid
    finally:
        await db.close()


async def save_meeting_vote(proposal_id, user_id, vote):
    """Сохраняет или обновляет голос участника."""
    if vote not in ("yes", "no", "maybe"):
        raise ValueError("Недопустимый вариант голосования.")

    db = await connect_db()

    try:
        await db.execute("""
            INSERT INTO meeting_votes (
                proposal_id, user_id, vote, voted_at
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(proposal_id, user_id) DO UPDATE SET
                vote = excluded.vote,
                voted_at = excluded.voted_at
        """, (proposal_id, user_id, vote, get_now()))

        await db.commit()
    finally:
        await db.close()
