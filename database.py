
import os
import uuid
import secrets
from datetime import datetime, timezone, date
from math import ceil

import aiosqlite


DB_PATH = os.getenv("DB_PATH", "calendar.db")


def get_now():
    return datetime.now(timezone.utc).isoformat()


async def connect_db():
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys = ON")
    return db


async def init_db():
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
                FOREIGN KEY (owner_id) REFERENCES users(telegram_id)
            );

            CREATE TABLE IF NOT EXISTS memberships (
                company_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                joined_at TEXT NOT NULL,
                PRIMARY KEY (company_id, user_id),
                FOREIGN KEY (company_id)
                    REFERENCES companies(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id)
                    REFERENCES users(telegram_id) ON DELETE CASCADE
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
                    (all_day = 1 AND start_hour IS NULL
                     AND end_hour IS NULL)
                    OR
                    (all_day = 0 AND start_hour >= 0
                     AND end_hour <= 24 AND start_hour < end_hour)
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
                    REFERENCES companies(id) ON DELETE CASCADE,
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
                    REFERENCES meeting_proposals(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id)
                    REFERENCES users(telegram_id) ON DELETE CASCADE
            );
        """)
        await db.commit()
    finally:
        await db.close()


# -------------------- ПОЛЬЗОВАТЕЛИ --------------------

async def upsert_user(telegram_id, username=None, first_name=None):
    db = await connect_db()
    try:
        await db.execute("""
            INSERT INTO users
                (telegram_id, username, first_name, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name
        """, (telegram_id, username, first_name, get_now()))
        await db.commit()
    finally:
        await db.close()


async def get_user_companies(user_id):
    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT
                c.id, c.name, c.invite_code, m.role
            FROM memberships m
            JOIN companies c ON c.id = m.company_id
            WHERE m.user_id = ?
            ORDER BY c.name
        """, (user_id,))
        return [dict(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


async def get_user_company_count(user_id):
    companies = await get_user_companies(user_id)
    return len(companies)


# -------------------- КОМПАНИИ --------------------

async def create_company(owner_id, name):
    name = name.strip()
    if not name:
        raise ValueError("Название компании не может быть пустым.")

    invite_code = secrets.token_urlsafe(8)
    db = await connect_db()
    try:
        cursor = await db.execute("""
            INSERT INTO companies (name, invite_code, owner_id, created_at)
            VALUES (?, ?, ?, ?)
        """, (name, invite_code, owner_id, get_now()))

        company_id = cursor.lastrowid

        await db.execute("""
            INSERT INTO memberships
                (company_id, user_id, role, joined_at)
            VALUES (?, ?, 'owner', ?)
        """, (company_id, owner_id, get_now()))

        await db.commit()
        return {
            "id": company_id,
            "name": name,
            "invite_code": invite_code
        }
    except Exception:
        await db.rollback()
        raise
    finally:
        await db.close()


async def join_company(user_id, invite_code):
    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT id FROM companies WHERE invite_code = ?
        """, (invite_code.strip(),))
        company = await cursor.fetchone()

        if company is None:
            return False

        cursor = await db.execute("""
            SELECT telegram_id FROM users WHERE telegram_id = ?
        """, (user_id,))
        if await cursor.fetchone() is None:
            return False

        await db.execute("""
            INSERT OR IGNORE INTO memberships
                (company_id, user_id, role, joined_at)
            VALUES (?, ?, 'member', ?)
        """, (company["id"], user_id, get_now()))

        await db.commit()
        return True
    finally:
        await db.close()


async def get_company(company_id):
    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT * FROM companies WHERE id = ?
        """, (company_id,))
        row = await cursor.fetchone()
        return dict(row) if row else None
    finally:
        await db.close()


async def is_company_member(company_id, user_id):
    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT 1 FROM memberships
            WHERE company_id = ? AND user_id = ?
        """, (company_id, user_id))
        return await cursor.fetchone() is not None
    finally:
        await db.close()


async def get_company_members(company_id):
    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT
                u.telegram_id,
                u.username,
                u.first_name,
                m.role
            FROM memberships m
            JOIN users u ON u.telegram_id = m.user_id
            WHERE m.company_id = ?
            ORDER BY m.joined_at
        """, (company_id,))
        return [dict(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


# -------------------- КАЛЕНДАРЬ И ЗАНЯТОСТЬ --------------------

async def get_busy_blocks(company_id, busy_date):
    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT
                b.*,
                u.username,
                u.first_name
            FROM busy_blocks b
            JOIN users u ON u.telegram_id = b.user_id
            WHERE b.company_id = ? AND b.busy_date = ?
            ORDER BY b.user_id, b.start_hour
        """, (company_id, busy_date))
        return [dict(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


async def get_user_busy_blocks(user_id, busy_date, company_id):
    if not await is_company_member(company_id, user_id):
        raise ValueError("Нет доступа к этому календарю.")

    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT * FROM busy_blocks
            WHERE user_id = ?
              AND busy_date = ?
              AND company_id = ?
            ORDER BY start_hour
        """, (user_id, busy_date, company_id))
        return [dict(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


def validate_blocks(blocks):
    if not isinstance(blocks, list):
        raise ValueError("Отметки должны быть списком.")

    if any(block.get("all_day") for block in blocks):
        if len(blocks) != 1:
            raise ValueError(
                "Отметка на весь день не может сочетаться с интервалами."
            )
        return

    sorted_blocks = sorted(
        blocks,
        key=lambda item: item.get("start_hour", -1)
    )

    previous_end = -1

    for block in sorted_blocks:
        start = block.get("start_hour")
        end = block.get("end_hour")

        if (
            not isinstance(start, int)
            or not isinstance(end, int)
            or not 0 <= start < end <= 24
        ):
            raise ValueError("Некорректный временной интервал.")

        if start < previous_end:
            raise ValueError("Интервалы занятости пересекаются.")

        previous_end = end


async def save_busy_blocks(user_id, busy_date, company_ids, blocks):
    """
    Заменяет отметки пользователя на выбранную дату
    во всех указанных календарях.

    Если переданы несколько company_ids, создаёт связанные
    копии с общим batch_id.

    Пустой blocks удаляет отметки в указанных календарях.
    """
    company_ids = list(dict.fromkeys(company_ids))

    if not company_ids:
        raise ValueError("Не выбраны календари.")

    try:
        date.fromisoformat(busy_date)
    except (TypeError, ValueError):
        raise ValueError("Некорректная дата.")

    validate_blocks(blocks)

    db = await connect_db()
    try:
        placeholders = ",".join("?" for _ in company_ids)

        cursor = await db.execute(
            f"""
            SELECT company_id FROM memberships
            WHERE user_id = ?
              AND company_id IN ({placeholders})
            """,
            [user_id, *company_ids]
        )

        allowed = {row["company_id"] for row in await cursor.fetchall()}

        if allowed != set(company_ids):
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

                start = None if all_day else block["start_hour"]
                end = None if all_day else block["end_hour"]

                await db.execute("""
                    INSERT INTO busy_blocks (
                        company_id, user_id, busy_date,
                        start_hour, end_hour, all_day,
                        batch_id, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    company_id, user_id, busy_date,
                    start, end, int(all_day),
                    batch_id, now, now
                ))

        await db.commit()
        return batch_id
    except Exception:
        await db.rollback()
        raise
    finally:
        await db.close()


async def delete_busy_blocks(user_id, busy_date, company_ids):
    await save_busy_blocks(
        user_id=user_id,
        busy_date=busy_date,
        company_ids=company_ids,
        blocks=[]
    )


async def get_busy_batch(batch_id, user_id):
    if not batch_id:
        return []

    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT * FROM busy_blocks
            WHERE batch_id = ? AND user_id = ?
            ORDER BY company_id, start_hour
        """, (batch_id, user_id))
        return [dict(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


# -------------------- ПОИСК СВОБОДНОГО ВРЕМЕНИ --------------------

async def find_common_free_slots(
    company_id,
    busy_date,
    duration=1,
    min_available_ratio=1.0
):
    """
    Ищет часовые интервалы нужной продолжительности.

    min_available_ratio:
        1.0 — свободны все участники;
        0.8 — свободны минимум 80% участников.

    Возвращает список возможных интервалов.
    """
    if not isinstance(duration, int) or not 1 <= duration <= 24:
        raise ValueError("Продолжительность должна быть от 1 до 24 часов.")

    if not 0 < min_available_ratio <= 1:
        raise ValueError("Доля свободных участников должна быть от 0 до 1.")

    members = await get_company_members(company_id)
    if not members:
        return []

    blocks = await get_busy_blocks(company_id, busy_date)
    member_ids = [member["telegram_id"] for member in members]

    busy_hours = {user_id: set() for user_id in member_ids}

    for block in blocks:
        user_id = block["user_id"]
        if user_id not in busy_hours:
            continue

        if block["all_day"]:
            busy_hours[user_id].update(range(24))
        else:
            busy_hours[user_id].update(
                range(block["start_hour"], block["end_hour"])
            )

    required = ceil(len(member_ids) * min_available_ratio)
    results = []

    for start in range(0, 25 - duration):
        end = start + duration

        free_users = [
            user_id for user_id in member_ids
            if all(
                hour not in busy_hours[user_id]
                for hour in range(start, end)
            )
        ]

        if len(free_users) >= required:
            results.append({
                "start_hour": start,
                "end_hour": end,
                "available_user_ids": free_users,
                "available_count": len(free_users),
                "total_count": len(member_ids)
            })

    return results


# -------------------- ПРЕДЛОЖЕНИЯ ВСТРЕЧ --------------------

async def save_meeting_proposal(
    company_id,
    created_by,
    meeting_date,
    start_hour,
    end_hour,
    title=None
):
    if not (0 <= start_hour < end_hour <= 24):
        raise ValueError("Некорректное время встречи.")

    if not await is_company_member(company_id, created_by):
        raise ValueError("Создатель не состоит в этой компании.")

    try:
        date.fromisoformat(meeting_date)
    except (TypeError, ValueError):
        raise ValueError("Некорректная дата встречи.")

    db = await connect_db()
    try:
        cursor = await db.execute("""
            INSERT INTO meeting_proposals (
                company_id, created_by, title,
                meeting_date, start_hour, end_hour, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            company_id, created_by, title,
            meeting_date, start_hour, end_hour, get_now()
        ))

        await db.commit()
        return cursor.lastrowid
    finally:
        await db.close()


async def get_meeting_proposals(company_id, status=None):
    db = await connect_db()
    try:
        if status:
            cursor = await db.execute("""
                SELECT
                    p.*,
                    u.username,
                    u.first_name
                FROM meeting_proposals p
                JOIN users u ON u.telegram_id = p.created_by
                WHERE p.company_id = ? AND p.status = ?
                ORDER BY p.meeting_date, p.start_hour
            """, (company_id, status))
        else:
            cursor = await db.execute("""
                SELECT
                    p.*,
                    u.username,
                    u.first_name
                FROM meeting_proposals p
                JOIN users u ON u.telegram_id = p.created_by
                WHERE p.company_id = ?
                ORDER BY p.meeting_date, p.start_hour
            """, (company_id,))

        return [dict(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


async def get_meeting_proposal(proposal_id):
    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT * FROM meeting_proposals WHERE id = ?
        """, (proposal_id,))
        row = await cursor.fetchone()
        return dict(row) if row else None
    finally:
        await db.close()


async def save_meeting_vote(proposal_id, user_id, vote):
    if vote not in ("yes", "no", "maybe"):
        raise ValueError("Недопустимый вариант голосования.")

    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT p.company_id, p.status
            FROM meeting_proposals p
            WHERE p.id = ?
        """, (proposal_id,))
        proposal = await cursor.fetchone()

        if proposal is None:
            raise ValueError("Предложение не найдено.")

        if proposal["status"] != "voting":
            raise ValueError("Голосование уже закрыто.")

        cursor = await db.execute("""
            SELECT 1 FROM memberships
            WHERE company_id = ? AND user_id = ?
        """, (proposal["company_id"], user_id))

        if await cursor.fetchone() is None:
            raise ValueError("Вы не состоите в этой компании.")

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


async def get_meeting_votes(proposal_id):
    db = await connect_db()
    try:
        cursor = await db.execute("""
            SELECT
                v.user_id,
                v.vote,
                v.voted_at,
                u.username,
                u.first_name
            FROM meeting_votes v
            JOIN users u ON u.telegram_id = v.user_id
            WHERE v.proposal_id = ?
            ORDER BY v.voted_at
        """, (proposal_id,))
        return [dict(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


async def update_meeting_status(proposal_id, status):
    if status not in ("voting", "accepted", "rejected", "cancelled"):
        raise ValueError("Недопустимый статус встречи.")

    db = await connect_db()
    try:
        await db.execute("""
            UPDATE meeting_proposals
            SET status = ?
            WHERE id = ?
        """, (status, proposal_id))
        await db.commit()
    finally:
        await db.close()
