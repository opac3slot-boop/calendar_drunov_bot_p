
import asyncio
import calendar
from datetime import date

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from config import BOT_TOKEN
from database import (
    init_db,
    upsert_user,
    create_company,
    join_company,
    get_user_companies,
    get_busy_blocks,
    save_busy_blocks,
    find_common_free_slots,
    get_company_members,
    get_month_statuses,
    save_meeting_proposal,
    get_meeting_proposals,
    get_meeting_proposal,
    get_meeting_votes,
    save_meeting_vote,
)


# ============================================================
# СОСТОЯНИЯ
# ============================================================

class CompanyStates(StatesGroup):
    waiting_for_company_name = State()
    waiting_for_invite_code = State()


class CalendarStates(StatesGroup):
    waiting_for_until_hour = State()
    waiting_for_interval = State()
    waiting_for_meeting = State()


# ============================================================
# ТЕКСТЫ И КЛАВИАТУРЫ
# ============================================================

MONTHS = [
    "январь", "февраль", "март", "апрель",
    "май", "июнь", "июль", "август",
    "сентябрь", "октябрь", "ноябрь", "декабрь",
]

MONTHS_GENITIVE = [
    "января", "февраля", "марта", "апреля",
    "мая", "июня", "июля", "августа",
    "сентября", "октября", "ноября", "декабря",
]

STATUS_MARKS = {
    "busy": "🟠",
    "all_busy": "🔴",
    "free": "🟢",
    "approved": "🩷",
}


def main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="Календарь"),
                KeyboardButton(text="Мои компании"),
            ],
            [
                KeyboardButton(text="Создать компанию"),
                KeyboardButton(text="Присоединиться к компании"),
            ],
            [
                KeyboardButton(text="Участники"),
                KeyboardButton(text="Предложения встреч"),
            ],
        ],
        resize_keyboard=True,
    )


def cancel_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="Отмена")]],
        resize_keyboard=True,
    )


def inline_button(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def format_date(date_string):
    value = date.fromisoformat(date_string)
    return (
        f"{value.day} "
        f"{MONTHS_GENITIVE[value.month - 1]} "
        f"{value.year}"
    )


def format_hour(hour):
    return "24:00" if hour == 24 else f"{hour:02d}:00"


def user_name(user):
    if user.get("first_name"):
        return user["first_name"]

    if user.get("username"):
        return "@" + user["username"]

    return f"Участник {user['telegram_id']}"


def company_name(companies, company_id):
    company = next(
        (item for item in companies if item["id"] == company_id),
        None,
    )
    return company["name"] if company else "Компания"


async def has_access(user_id, company_id):
    companies = await get_user_companies(user_id)
    return any(item["id"] == company_id for item in companies)


def month_title(year, month):
    return f"{MONTHS[month - 1].capitalize()} {year}"


# ============================================================
# КАЛЕНДАРЬ
# ============================================================

async def month_keyboard(company_id, year, month):
    statuses = await get_month_statuses(company_id, year, month)

    previous_year = year
    previous_month = month - 1

    if previous_month == 0:
        previous_month = 12
        previous_year -= 1

    next_year = year
    next_month = month + 1

    if next_month == 13:
        next_month = 1
        next_year += 1

    keyboard = [
        [
            inline_button(
                "‹",
                f"month:{company_id}:{previous_year}:{previous_month}",
            ),
            inline_button(
                month_title(year, month),
                "noop",
            ),
            inline_button(
                "›",
                f"month:{company_id}:{next_year}:{next_month}",
            ),
        ],
        [
            inline_button(day, "noop")
            for day in ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
        ],
    ]

    for week in calendar.monthcalendar(year, month):
        row = []

        for day_number in week:
            if day_number == 0:
                row.append(inline_button("·", "noop"))
                continue

            date_string = (
                f"{year:04d}-{month:02d}-{day_number:02d}"
            )

            status = statuses.get(date_string, "free")
            mark = STATUS_MARKS.get(status, "🟢")

            row.append(
                inline_button(
                    f"{mark}{day_number}",
                    f"day:{company_id}:{date_string}",
                )
            )

        keyboard.append(row)

    keyboard.append([
        inline_button(
            "Участники",
            f"members:{company_id}",
        ),
    ])

    keyboard.append([
        inline_button(
            "Предложения встреч",
            f"meetings:{company_id}",
        ),
    ])

    keyboard.append([
        inline_button(
            "К списку компаний",
            "companies",
        ),
    ])

    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def busy_menu(company_id, date_string):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                inline_button(
                    "Занят весь день",
                    f"busyall:{company_id}:{date_string}",
                ),
            ],
            [
                inline_button(
                    "Занят до определённого часа",
                    f"until:{company_id}:{date_string}",
                ),
            ],
            [
                inline_button(
                    "Занят в промежутке",
                    f"interval:{company_id}:{date_string}",
                ),
            ],
            [
                inline_button(
                    "Отметить день свободным",
                    f"free:{company_id}:{date_string}",
                ),
            ],
            [
                inline_button(
                    "Назад к дате",
                    f"day:{company_id}:{date_string}",
                ),
            ],
        ]
    )


def scope_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                inline_button(
                    "Только в этом календаре",
                    "scope:one",
                ),
            ],
            [
                inline_button(
                    "Во всех моих календарях",
                    "scope:all",
                ),
            ],
            [
                inline_button("Отмена", "scope:cancel"),
            ],
        ]
    )


def common_ratio_keyboard(company_id, date_string):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                inline_button(
                    "Свободны все участники",
                    f"commonratio:{company_id}:{date_string}:1.0",
                ),
            ],
            [
                inline_button(
                    "Свободно не менее 80%",
                    f"commonratio:{company_id}:{date_string}:0.8",
                ),
            ],
            [
                inline_button(
                    "Назад к дате",
                    f"day:{company_id}:{date_string}",
                ),
            ],
        ]
    )


# ============================================================
# СТАРТ
# ============================================================

async def start_handler(message: Message, state: FSMContext):
    await state.clear()

    user = message.from_user

    await upsert_user(
        telegram_id=user.id,
        username=user.username,
        first_name=user.first_name,
    )

    await message.answer(
        "Привет! Это общий календарь для планирования встреч "
        "и свободного времени.\n\n"
        "Создай компанию или присоединись к существующей. "
        "После этого сможешь отмечать занятость, смотреть "
        "расписание участников и находить общее свободное время.",
        reply_markup=main_keyboard(),
    )


# ============================================================
# СОЗДАНИЕ И ВСТУПЛЕНИЕ В КОМПАНИИ
# ============================================================

async def create_company_handler(message: Message, state: FSMContext):
    await state.set_state(CompanyStates.waiting_for_company_name)

    await message.answer(
        "Как будет называться компания?",
        reply_markup=cancel_keyboard(),
    )


async def company_name_handler(message: Message, state: FSMContext):
    name = (message.text or "").strip()

    if len(name) < 2:
        await message.answer("Название слишком короткое. Введи ещё раз.")
        return

    if len(name) > 50:
        await message.answer("Максимальная длина названия — 50 символов.")
        return

    company = await create_company(
        owner_id=message.from_user.id,
        name=name,
    )

    await state.clear()

    await message.answer(
        f"Компания «{company['name']}» создана!\n\n"
        f"Код приглашения:\n{company['invite_code']}\n\n"
        "Отправь его участникам, которых хочешь пригласить.",
        reply_markup=main_keyboard(),
    )


async def join_company_handler(message: Message, state: FSMContext):
    await state.set_state(CompanyStates.waiting_for_invite_code)

    await message.answer(
        "Введи код приглашения.",
        reply_markup=cancel_keyboard(),
    )


async def invite_code_handler(message: Message, state: FSMContext, bot: Bot):
    user_id = message.from_user.id
    before = await get_user_companies(user_id)
    old_ids = {company["id"] for company in before}

    success = await join_company(
        user_id=user_id,
        invite_code=(message.text or "").strip(),
    )

    await state.clear()

    if not success:
        await message.answer(
            "Не удалось найти компанию с таким кодом. Проверь его.",
            reply_markup=main_keyboard(),
        )
        return

    after = await get_user_companies(user_id)
    new_companies = [
        company for company in after
        if company["id"] not in old_ids
    ]

    if not new_companies:
        await message.answer(
            "Ты уже состоишь в этой компании.",
            reply_markup=main_keyboard(),
        )
        return

    company = new_companies[0]
    member_name = (
        message.from_user.first_name
        or message.from_user.username
        or "Новый участник"
    )

    members = await get_company_members(company["id"])

    for member in members:
        if member["telegram_id"] == user_id:
            continue

        try:
            await bot.send_message(
                member["telegram_id"],
                f"В компанию «{company['name']}» присоединился "
                f"новый участник: {member_name}.",
            )
        except Exception:
            pass

    await message.answer(
        f"Ты успешно присоединился к компании «{company['name']}»!",
        reply_markup=main_keyboard(),
    )


async def my_companies_handler(message: Message):
    companies = await get_user_companies(message.from_user.id)

    if not companies:
        await message.answer(
            "Ты пока не состоишь ни в одной компании.",
            reply_markup=main_keyboard(),
        )
        return

    roles = {
        "owner": "создатель",
        "admin": "администратор",
        "member": "участник",
    }

    lines = ["Твои компании:\n"]

    for number, company in enumerate(companies, start=1):
        lines.append(
            f"{number}. {company['name']} — "
            f"{roles.get(company['role'], 'участник')}"
        )

    await message.answer(
        "\n".join(lines),
        reply_markup=main_keyboard(),
    )


async def companies_callback(callback: CallbackQuery):
    companies = await get_user_companies(callback.from_user.id)

    if not companies:
        await callback.answer(
            "У тебя пока нет компаний.",
            show_alert=True,
        )
        return

    buttons = [
        [
            inline_button(
                company["name"],
                f"open:{company['id']}",
            )
        ]
        for company in companies
    ]

    await callback.message.edit_text(
        "Выбери календарь:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )

    await callback.answer()


# ============================================================
# СПИСОК УЧАСТНИКОВ
# ============================================================

async def send_members(message_or_callback, company_id):
    members = await get_company_members(company_id)

    if not members:
        text = "В этой компании пока нет участников."
    else:
        lines = ["Участники компании:\n"]

        role_names = {
            "owner": "создатель",
            "admin": "администратор",
            "member": "участник",
        }

        for number, member in enumerate(members, start=1):
            lines.append(
                f"{number}. {user_name(member)} "
                f"— {role_names.get(member['role'], 'участник')}"
            )

        text = "\n".join(lines)

    if isinstance(message_or_callback, CallbackQuery):
        await message_or_callback.message.answer(text)
        await message_or_callback.answer()
    else:
        await message_or_callback.answer(text)


async def members_callback(callback: CallbackQuery):
    _, company_id = callback.data.split(":")
    company_id = int(company_id)

    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await send_members(callback, company_id)


async def members_menu_handler(message: Message):
    companies = await get_user_companies(message.from_user.id)

    if not companies:
        await message.answer("Сначала создай компанию или вступи в неё.")
        return

    buttons = [
        [
            inline_button(
                company["name"],
                f"members:{company['id']}",
            )
        ]
        for company in companies
    ]

    await message.answer(
        "Выбери компанию:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


# ============================================================
# ОТКРЫТИЕ КАЛЕНДАРЯ
# ============================================================

async def calendar_handler(message: Message):
    companies = await get_user_companies(message.from_user.id)

    if not companies:
        await message.answer(
            "Сначала создай компанию или присоединись к существующей.",
            reply_markup=main_keyboard(),
        )
        return

    buttons = [
        [
            inline_button(
                company["name"],
                f"open:{company['id']}",
            )
        ]
        for company in companies
    ]

    await message.answer(
        "Выбери компанию, календарь которой хочешь открыть:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


async def open_company_callback(callback: CallbackQuery):
    company_id = int(callback.data.split(":")[1])

    companies = await get_user_companies(callback.from_user.id)
    company = next(
        (item for item in companies if item["id"] == company_id),
        None,
    )

    if not company:
        await callback.answer(
            "Нет доступа к этому календарю.",
            show_alert=True,
        )
        return

    now = date.today()

    await callback.message.edit_text(
        f"Календарь компании «{company['name']}»\n\n"
        "Обозначения:\n"
        "🟠 — кто-то занят\n"
        "🔴 — все участники заняты\n"
        "🟢 — все свободны\n"
        "🩷 — встреча утверждена всеми\n\n"
        "Выбери дату:",
        reply_markup=await month_keyboard(
            company_id,
            now.year,
            now.month,
        ),
    )

    await callback.answer()


async def month_callback(callback: CallbackQuery):
    _, company_id, year, month = callback.data.split(":")

    company_id = int(company_id)
    year = int(year)
    month = int(month)

    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.message.edit_text(
        f"Календарь компании "
        f"«{company_name(await get_user_companies(callback.from_user.id), company_id)}»\n\n"
        "Обозначения:\n"
        "🟠 — кто-то занят\n"
        "🔴 — все участники заняты\n"
        "🟢 — все свободны\n"
        "🩷 — встреча утверждена всеми\n\n"
        "Выбери дату:",
        reply_markup=await month_keyboard(
            company_id,
            year,
            month,
        ),
    )

    await callback.answer()


async def back_month_callback(callback: CallbackQuery):
    _, company_id, date_string = callback.data.split(":")

    company_id = int(company_id)
    year, month, _ = map(int, date_string.split("-"))

    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.message.edit_text(
        "Выбери дату:",
        reply_markup=await month_keyboard(
            company_id,
            year,
            month,
        ),
    )

    await callback.answer()


# ============================================================
# ПРОСМОТР ЗАНЯТОСТИ НА ДАТУ
# ============================================================

async def show_day(callback: CallbackQuery, company_id, date_string):
    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    blocks = await get_busy_blocks(company_id, date_string)
    members = await get_company_members(company_id)

    busy_by_user = {}

    for block in blocks:
        busy_by_user.setdefault(block["user_id"], []).append(block)

    lines = [
        f"Дата: {format_date(date_string)}",
        "",
        "Занятость участников:",
        "",
    ]

    for member in members:
        name = user_name(member)
        user_blocks = busy_by_user.get(member["telegram_id"], [])

        if not user_blocks:
            status = "Свободен весь день"
        elif any(block["all_day"] for block in user_blocks):
            status = "Занят весь день"
        else:
            intervals = [
                f"{format_hour(block['start_hour'])}–"
                f"{format_hour(block['end_hour'])}"
                for block in user_blocks
            ]
            status = "Занят: " + ", ".join(intervals)

        lines.append(f"{name}: {status}")

    lines.extend(["", "Выбери действие:"])

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                inline_button(
                    "Отметить или изменить занятость",
                    f"mark:{company_id}:{date_string}",
                ),
            ],
            [
                inline_button(
                    "Найти общее свободное время",
                    f"common:{company_id}:{date_string}",
                ),
            ],
            [
                inline_button(
                    "Предложить встречу",
                    f"propose:{company_id}:{date_string}",
                ),
            ],
            [
                inline_button(
                    "Участники компании",
                    f"members:{company_id}",
                ),
            ],
            [
                inline_button(
                    "Назад к календарю",
                    f"backmonth:{company_id}:{date_string}",
                ),
            ],
        ]
    )

    await callback.message.edit_text(
        "\n".join(lines),
        reply_markup=keyboard,
    )


async def day_callback(callback: CallbackQuery):
    _, company_id, date_string = callback.data.split(":")

    await show_day(
        callback,
        int(company_id),
        date_string,
    )

    await callback.answer()


# ============================================================
# ОТМЕТКИ ЗАНЯТОСТИ
# ============================================================

async def mark_callback(callback: CallbackQuery):
    _, company_id, date_string = callback.data.split(":")
    company_id = int(company_id)

    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.message.edit_text(
        f"Отметка занятости на {format_date(date_string)}.\n\n"
        "Новая отметка заменит предыдущую занятость "
        "на эту дату в выбранном календаре.",
        reply_markup=busy_menu(company_id, date_string),
    )

    await callback.answer()


async def ask_scope(callback, state, company_id, date_string, blocks):
    companies = await get_user_companies(callback.from_user.id)

    if not any(item["id"] == company_id for item in companies):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    if len(companies) == 1:
        await save_busy_blocks(
            user_id=callback.from_user.id,
            busy_date=date_string,
            company_ids=[company_id],
            blocks=blocks,
        )

        await state.clear()

        await callback.message.edit_text(
            "Отметка сохранена.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[
                    inline_button(
                        "Вернуться к дате",
                        f"day:{company_id}:{date_string}",
                    )
                ]]
            ),
        )
        return

    await state.update_data(
        company_id=company_id,
        busy_date=date_string,
        blocks=blocks,
    )

    await callback.message.edit_text(
        "Ты состоишь в нескольких компаниях.\n\n"
        "Где сохранить эту отметку?",
        reply_markup=scope_keyboard(),
    )


async def busy_all_callback(callback: CallbackQuery, state: FSMContext):
    _, company_id, date_string = callback.data.split(":")

    await ask_scope(
        callback,
        state,
        int(company_id),
        date_string,
        [{"all_day": True}],
    )

    await callback.answer()


async def until_callback(callback: CallbackQuery, state: FSMContext):
    _, company_id, date_string = callback.data.split(":")
    company_id = int(company_id)

    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await state.clear()
    await state.update_data(
        company_id=company_id,
        busy_date=date_string,
    )
    await state.set_state(CalendarStates.waiting_for_until_hour)

    await callback.message.answer(
        "До какого часа ты занят?\n\n"
        "Введи число от 1 до 24.\n"
        "Например, 14 означает, что ты занят до 14:00.",
        reply_markup=cancel_keyboard(),
    )

    await callback.answer()


async def until_hour_handler(message: Message, state: FSMContext):
    try:
        end_hour = int((message.text or "").strip())

        if not 1 <= end_hour <= 24:
            raise ValueError
    except ValueError:
        await message.answer("Введи целое число от 1 до 24.")
        return

    data = await state.get_data()

    blocks = [{
        "start_hour": 0,
        "end_hour": end_hour,
        "all_day": False,
    }]

    companies = await get_user_companies(message.from_user.id)

    if len(companies) == 1:
        await save_busy_blocks(
            user_id=message.from_user.id,
            busy_date=data["busy_date"],
            company_ids=[data["company_id"]],
            blocks=blocks,
        )

        await state.clear()
        await message.answer(
            "Отметка сохранена.",
            reply_markup=main_keyboard(),
        )
        return

    await state.update_data(blocks=blocks)

    await message.answer(
        "Где сохранить отметку?",
        reply_markup=scope_keyboard(),
    )


async def interval_callback(callback: CallbackQuery, state: FSMContext):
    _, company_id, date_string = callback.data.split(":")
    company_id = int(company_id)

    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await state.clear()
    await state.update_data(
        company_id=company_id,
        busy_date=date_string,
    )
    await state.set_state(CalendarStates.waiting_for_interval)

    await callback.message.answer(
        "Введи промежуток в формате:\n"
        "начало конец\n\n"
        "Например: 10 16\n"
        "Это означает занятость с 10:00 до 16:00.",
        reply_markup=cancel_keyboard(),
    )

    await callback.answer()


async def interval_handler(message: Message, state: FSMContext):
    try:
        parts = (message.text or "").strip().split()

        if len(parts) != 2:
            raise ValueError

        start_hour, end_hour = map(int, parts)

        if not 0 <= start_hour < end_hour <= 24:
            raise ValueError

    except ValueError:
        await message.answer(
            "Неверный формат. Введи два числа от 0 до 24.\n"
            "Например: 10 16."
        )
        return

    data = await state.get_data()

    blocks = [{
        "start_hour": start_hour,
        "end_hour": end_hour,
        "all_day": False,
    }]

    companies = await get_user_companies(message.from_user.id)

    if len(companies) == 1:
        await save_busy_blocks(
            user_id=message.from_user.id,
            busy_date=data["busy_date"],
            company_ids=[data["company_id"]],
            blocks=blocks,
        )

        await state.clear()
        await message.answer(
            "Отметка сохранена.",
            reply_markup=main_keyboard(),
        )
        return

    await state.update_data(blocks=blocks)

    await message.answer(
        "Где сохранить отметку?",
        reply_markup=scope_keyboard(),
    )


async def free_callback(callback: CallbackQuery, state: FSMContext):
    _, company_id, date_string = callback.data.split(":")

    await ask_scope(
        callback,
        state,
        int(company_id),
        date_string,
        [],
    )

    await callback.answer()


async def scope_callback(callback: CallbackQuery, state: FSMContext):
    choice = callback.data.split(":")[1]

    if choice == "cancel":
        await state.clear()
        await callback.message.edit_text("Действие отменено.")
        await callback.answer()
        return

    data = await state.get_data()

    if not data.get("company_id") or not data.get("busy_date"):
        await state.clear()
        await callback.answer(
            "Действие устарело. Начни заново.",
            show_alert=True,
        )
        return

    companies = await get_user_companies(callback.from_user.id)

    if choice == "one":
        company_ids = [data["company_id"]]
    else:
        company_ids = [company["id"] for company in companies]

    if data["company_id"] not in company_ids:
        await state.clear()
        await callback.answer("Нет доступа.", show_alert=True)
        return

    try:
        await save_busy_blocks(
            user_id=callback.from_user.id,
            busy_date=data["busy_date"],
            company_ids=company_ids,
            blocks=data.get("blocks", []),
        )
    except ValueError as error:
        await callback.answer(str(error), show_alert=True)
        return

    await state.clear()

    await callback.message.edit_text(
        "Отметка сохранена.",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[
                inline_button(
                    "Вернуться к дате",
                    f"day:{data['company_id']}:{data['busy_date']}",
                )
            ]]
        ),
    )

    await callback.answer()


# ============================================================
# ПОИСК ОБЩЕГО СВОБОДНОГО ВРЕМЕНИ
# ============================================================

async def common_callback(callback: CallbackQuery):
    _, company_id, date_string = callback.data.split(":")
    company_id = int(company_id)

    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.message.edit_text(
        f"Поиск свободного времени на {format_date(date_string)}.\n\n"
        "Выбери, сколько участников должно быть свободно:",
        reply_markup=common_ratio_keyboard(company_id, date_string),
    )

    await callback.answer()


async def common_ratio_callback(callback: CallbackQuery):
    _, company_id, date_string, ratio_string = callback.data.split(":")

    company_id = int(company_id)
    ratio = float(ratio_string)

    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    slots = await find_common_free_slots(
        company_id=company_id,
        busy_date=date_string,
        duration=1,
        min_available_ratio=ratio,
    )

    if not slots:
        text = (
            "На эту дату не найдено подходящих свободных часов "
            "для выбранного количества участников."
        )
    else:
        threshold = (
            "все участники"
            if ratio == 1.0
            else "не менее 80% участников"
        )

        lines = [
            f"Свободное время на {format_date(date_string)}:",
            f"Условие: {threshold}.",
            "",
        ]

        for slot in slots:
            lines.append(
                f"{format_hour(slot['start_hour'])}–"
                f"{format_hour(slot['end_hour'])} "
                f"({slot['available_count']}/{slot['total_count']} свободны)"
            )

            names = []
            members = await get_company_members(company_id)
            member_map = {
                member["telegram_id"]: user_name(member)
                for member in members
            }

            for user_id in slot["available_user_ids"]:
                names.append(member_map.get(user_id, str(user_id)))

            lines.append("Свободны: " + ", ".join(names))
            lines.append("")

        text = "\n".join(lines)

    await callback.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[
                inline_button(
                    "Назад к дате",
                    f"day:{company_id}:{date_string}",
                )
            ]]
        ),
    )

    await callback.answer()


# ============================================================
# ПРЕДЛОЖЕНИЯ ВСТРЕЧ
# ============================================================

async def propose_callback(callback: CallbackQuery, state: FSMContext):
    _, company_id, date_string = callback.data.split(":")
    company_id = int(company_id)

    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await state.clear()
    await state.update_data(
        company_id=company_id,
        meeting_date=date_string,
    )
    await state.set_state(CalendarStates.waiting_for_meeting)

    await callback.message.answer(
        "Предложение встречи.\n\n"
        "Введи время и название встречи в формате:\n"
        "начало конец название\n\n"
        "Например:\n"
        "14 16 Обсуждение проекта",
        reply_markup=cancel_keyboard(),
    )

    await callback.answer()


async def meeting_handler(message: Message, state: FSMContext, bot: Bot):
    parts = (message.text or "").strip().split(maxsplit=2)

    if len(parts) < 2:
        await message.answer(
            "Введи время в формате: 14 16 Название встречи."
        )
        return

    try:
        start_hour = int(parts[0])
        end_hour = int(parts[1])

        if not 0 <= start_hour < end_hour <= 24:
            raise ValueError

    except ValueError:
        await message.answer(
            "Проверь время. Начало и конец должны быть числами от 0 до 24."
        )
        return

    title = parts[2] if len(parts) == 3 else "Встреча"
    data = await state.get_data()

    if not await has_access(message.from_user.id, data["company_id"]):
        await state.clear()
        await message.answer("Нет доступа к этой компании.")
        return

    proposal_id = await save_meeting_proposal(
        company_id=data["company_id"],
        created_by=message.from_user.id,
        meeting_date=data["meeting_date"],
        start_hour=start_hour,
        end_hour=end_hour,
        title=title,
    )

    members = await get_company_members(data["company_id"])

    for member in members:
        try:
            await bot.send_message(
                member["telegram_id"],
                "В вашей компании предложена встреча:\n\n"
                f"{title}\n"
                f"Дата: {format_date(data['meeting_date'])}\n"
                f"Время: {format_hour(start_hour)}–{format_hour(end_hour)}\n\n"
                "Открой календарь и проголосуй.",
            )
        except Exception:
            pass

    await state.clear()

    await message.answer(
        f"Предложение встречи «{title}» создано.\n"
        "Участникам отправлены уведомления.",
        reply_markup=main_keyboard(),
    )


async def meetings_menu_handler(message: Message):
    companies = await get_user_companies(message.from_user.id)

    if not companies:
        await message.answer("Сначала создай компанию или вступи в неё.")
        return

    buttons = [
        [
            inline_button(
                company["name"],
                f"meetings:{company['id']}",
            )
        ]
        for company in companies
    ]

    await message.answer(
        "Выбери компанию:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


async def meetings_callback(callback: CallbackQuery):
    company_id = int(callback.data.split(":")[1])

    if not await has_access(callback.from_user.id, company_id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    proposals = await get_meeting_proposals(company_id)

    if not proposals:
        await callback.message.answer(
            "В этой компании пока нет предложений встреч."
        )
        await callback.answer()
        return

    buttons = []

    for proposal in proposals:
        title = proposal["title"] or "Встреча"

        status_names = {
            "voting": "голосование",
            "accepted": "утверждена",
            "rejected": "отклонена",
            "cancelled": "отменена",
        }

        label = (
            f"{title} — {format_date(proposal['meeting_date'])} "
            f"({status_names.get(proposal['status'], proposal['status'])})"
        )

        buttons.append([
            inline_button(
                label[:60],
                f"proposal:{proposal['id']}",
            )
        ])

    await callback.message.answer(
        "Предложения встреч:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )

    await callback.answer()


async def proposal_callback(callback: CallbackQuery):
    proposal_id = int(callback.data.split(":")[1])

    proposal = await get_meeting_proposal(proposal_id)

    if not proposal:
        await callback.answer("Предложение не найдено.", show_alert=True)
        return

    if not await has_access(callback.from_user.id, proposal["company_id"]):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    votes = await get_meeting_votes(proposal_id)

    vote_names = {
        "yes": "Согласен",
        "no": "Не могу",
        "maybe": "Пока не знаю",
    }

    status_names = {
        "voting": "Идёт голосование",
        "accepted": "Встреча утверждена всеми участниками",
        "rejected": "Встреча отклонена",
        "cancelled": "Встреча отменена",
    }

    lines = [
        proposal["title"] or "Встреча",
        "",
        f"Дата: {format_date(proposal['meeting_date'])}",
        (
            f"Время: {format_hour(proposal['start_hour'])}–"
            f"{format_hour(proposal['end_hour'])}"
        ),
        "",
        status_names.get(proposal["status"], proposal["status"]),
        "",
        "Голоса:",
    ]

    if votes:
        for vote in votes:
            name = (
                vote.get("first_name")
                or (
                    "@" + vote["username"]
                    if vote.get("username")
                    else str(vote["user_id"])
                )
            )
            lines.append(f"{name}: {vote_names[vote['vote']]}")
    else:
        lines.append("Пока никто не проголосовал.")

    keyboard = []

    if proposal["status"] == "voting":
        keyboard = [
            [
                inline_button("Согласен", f"vote:{proposal_id}:yes"),
                inline_button("Не могу", f"vote:{proposal_id}:no"),
            ],
            [
                inline_button("Пока не знаю", f"vote:{proposal_id}:maybe"),
            ],
        ]

    await callback.message.answer(
        "\n".join(lines),
        reply_markup=(
            InlineKeyboardMarkup(inline_keyboard=keyboard)
            if keyboard else None
        ),
    )

    await callback.answer()


async def vote_callback(callback: CallbackQuery, bot: Bot):
    _, proposal_id_string, vote = callback.data.split(":")
    proposal_id = int(proposal_id_string)

    try:
        result = await save_meeting_vote(
            proposal_id=proposal_id,
            user_id=callback.from_user.id,
            vote=vote,
        )
    except ValueError as error:
        await callback.answer(str(error), show_alert=True)
        return

    await callback.answer("Твой голос сохранён.")

    proposal = await get_meeting_proposal(proposal_id)

    if not proposal:
        return

    votes = await get_meeting_votes(proposal_id)

    vote_names = {
        "yes": "Согласен",
        "no": "Не могу",
        "maybe": "Пока не знаю",
    }

    status_names = {
        "voting": "Идёт голосование",
        "accepted": "Встреча утверждена всеми участниками",
        "rejected": "Встреча отклонена",
        "cancelled": "Встреча отменена",
    }

    lines = [
        proposal["title"] or "Встреча",
        "",
        f"Дата: {format_date(proposal['meeting_date'])}",
        (
            f"Время: {format_hour(proposal['start_hour'])}–"
            f"{format_hour(proposal['end_hour'])}"
        ),
        "",
        status_names.get(result["status"], result["status"]),
        "",
        "Голоса:",
    ]

    for item in votes:
        name = (
            item.get("first_name")
            or (
                "@" + item["username"]
                if item.get("username")
                else str(item["user_id"])
            )
        )
        lines.append(f"{name}: {vote_names[item['vote']]}")

    keyboard = []

    if result["status"] == "voting":
        keyboard = [
            [
                inline_button("Согласен", f"vote:{proposal_id}:yes"),
                inline_button("Не могу", f"vote:{proposal_id}:no"),
            ],
            [
                inline_button("Пока не знаю", f"vote:{proposal_id}:maybe"),
            ],
        ]

    try:
        await callback.message.edit_text(
            "\n".join(lines),
            reply_markup=(
                InlineKeyboardMarkup(inline_keyboard=keyboard)
                if keyboard else None
            ),
        )
    except Exception:
        pass

    # Если встреча получила окончательный статус, уведомляем компанию.
    if result["status"] in ("accepted", "rejected"):
        members = await get_company_members(proposal["company_id"])

        notification = (
            "Встреча утверждена всеми участниками."
            if result["status"] == "accepted"
            else "Голосование завершено. Встреча не утверждена."
        )

        for member in members:
            try:
                await bot.send_message(
                    member["telegram_id"],
                    f"{proposal['title'] or 'Встреча'}\n"
                    f"{format_date(proposal['meeting_date'])}\n"
                    f"{notification}",
                )
            except Exception:
                pass


# ============================================================
# ОТМЕНА ДЕЙСТВИЯ
# ============================================================

async def cancel_handler(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "Действие отменено.",
        reply_markup=main_keyboard(),
    )


# ============================================================
# ЗАПУСК
# ============================================================

async def main():
    await init_db()

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())

    # Команды
    dp.message.register(start_handler, CommandStart())
    dp.message.register(cancel_handler, F.text == "Отмена")

    # Главное меню
    dp.message.register(
        create_company_handler,
        F.text == "Создать компанию",
    )
    dp.message.register(
        join_company_handler,
        F.text == "Присоединиться к компании",
    )
    dp.message.register(
        my_companies_handler,
        F.text == "Мои компании",
    )
    dp.message.register(
        calendar_handler,
        F.text == "Календарь",
    )
    dp.message.register(
        calendar_handler,
        Command("calendar"),
    )
    dp.message.register(
        members_menu_handler,
        F.text == "Участники",
    )
    dp.message.register(
        meetings_menu_handler,
        F.text == "Предложения встреч",
    )

    # Состояния
    dp.message.register(
        company_name_handler,
        CompanyStates.waiting_for_company_name,
    )
    dp.message.register(
        invite_code_handler,
        CompanyStates.waiting_for_invite_code,
    )
    dp.message.register(
        until_hour_handler,
        CalendarStates.waiting_for_until_hour,
    )
    dp.message.register(
        interval_handler,
        CalendarStates.waiting_for_interval,
    )
    dp.message.register(
        meeting_handler,
        CalendarStates.waiting_for_meeting,
    )

    # Компании и календарь
    dp.callback_query.register(
        companies_callback,
        F.data == "companies",
    )
    dp.callback_query.register(
        open_company_callback,
        F.data.startswith("open:"),
    )
    dp.callback_query.register(
        month_callback,
        F.data.startswith("month:"),
    )
    dp.callback_query.register(
        day_callback,
        F.data.startswith("day:"),
    )
    dp.callback_query.register(
        back_month_callback,
        F.data.startswith("backmonth:"),
    )
    dp.callback_query.register(
        members_callback,
        F.data.startswith("members:"),
    )

    # Отметки занятости
    dp.callback_query.register(
        mark_callback,
        F.data.startswith("mark:"),
    )
    dp.callback_query.register(
        busy_all_callback,
        F.data.startswith("busyall:"),
    )
    dp.callback_query.register(
        until_callback,
        F.data.startswith("until:"),
    )
    dp.callback_query.register(
        interval_callback,
        F.data.startswith("interval:"),
    )
    dp.callback_query.register(
        free_callback,
        F.data.startswith("free:"),
    )
    dp.callback_query.register(
        scope_callback,
        F.data.startswith("scope:"),
    )

    # Свободное время
    dp.callback_query.register(
        common_callback,
        F.data.startswith("common:"),
    )
    dp.callback_query.register(
        common_ratio_callback,
        F.data.startswith("commonratio:"),
    )

    # Встречи
    dp.callback_query.register(
        propose_callback,
        F.data.startswith("propose:"),
    )
    dp.callback_query.register(
        meetings_callback,
        F.data.startswith("meetings:"),
    )
    dp.callback_query.register(
        proposal_callback,
        F.data.startswith("proposal:"),
    )
    dp.callback_query.register(
        vote_callback,
        F.data.startswith("vote:"),
    )

    # Кнопки-заглушки календаря
    dp.callback_query.register(
        lambda callback: callback.answer(),
        F.data == "noop",
    )

    print("Бот запущен!")

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
