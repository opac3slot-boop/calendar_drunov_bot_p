
import asyncio

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton

from config import BOT_TOKEN
from database import (
    init_db,
    upsert_user,
    create_company,
    join_company,
    get_user_companies,
)


# ---------- Состояния пользователя ----------

class CompanyStates(StatesGroup):
    waiting_for_company_name = State()
    waiting_for_invite_code = State()


# ---------- Клавиатуры ----------

def main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="Создать компанию"),
                KeyboardButton(text="Присоединиться к компании"),
            ],
            [
                KeyboardButton(text="Мои компании"),
            ],
        ],
        resize_keyboard=True,
    )


def cancel_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Отмена")],
        ],
        resize_keyboard=True,
    )


# ---------- Запуск и регистрация ----------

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
        "Для начала создай свою компанию или присоединись "
        "к уже существующей.",
        reply_markup=main_keyboard(),
    )


# ---------- Создание компании ----------

async def create_company_handler(
    message: Message,
    state: FSMContext,
):
    await state.set_state(CompanyStates.waiting_for_company_name)

    await message.answer(
        "Как будет называться компания?",
        reply_markup=cancel_keyboard(),
    )


async def company_name_handler(
    message: Message,
    state: FSMContext,
):
    name = message.text.strip()

    if len(name) < 2:
        await message.answer(
            "Название слишком короткое. Введи название ещё раз."
        )
        return

    if len(name) > 50:
        await message.answer(
            "Название слишком длинное. Максимум 50 символов."
        )
        return

    company = await create_company(
        owner_id=message.from_user.id,
        name=name,
    )

    await state.clear()

    await message.answer(
        f"Компания «{company['name']}» создана!\n\n"
        f"Код приглашения:\n"
        f"{company['invite_code']}\n\n"
        "Отправь этот код друзьям, чтобы они могли присоединиться.",
        reply_markup=main_keyboard(),
    )


# ---------- Присоединение к компании ----------

async def join_company_handler(
    message: Message,
    state: FSMContext,
):
    await state.set_state(CompanyStates.waiting_for_invite_code)

    await message.answer(
        "Введи код приглашения, который тебе отправили.",
        reply_markup=cancel_keyboard(),
    )


async def invite_code_handler(
    message: Message,
    state: FSMContext,
):
    invite_code = message.text.strip()

    success = await join_company(
        user_id=message.from_user.id,
        invite_code=invite_code,
    )

    await state.clear()

    if success:
        await message.answer(
            "Ты успешно присоединился к компании!",
            reply_markup=main_keyboard(),
        )
    else:
        await message.answer(
            "Не удалось найти компанию с таким кодом. "
            "Проверь его и попробуй ещё раз.",
            reply_markup=main_keyboard(),
        )


# ---------- Список компаний ----------

async def my_companies_handler(message: Message):
    companies = await get_user_companies(message.from_user.id)

    if not companies:
        await message.answer(
            "Пока ты не состоишь ни в одной компании.\n"
            "Можешь создать свою или присоединиться по коду.",
            reply_markup=main_keyboard(),
        )
        return

    lines = ["Твои компании:\n"]

    for number, company in enumerate(companies, start=1):
        role = company["role"]

        if role == "owner":
            role_text = "создатель"
        elif role == "admin":
            role_text = "администратор"
        else:
            role_text = "участник"

        lines.append(
            f"{number}. {company['name']} — {role_text}"
        )

    await message.answer(
        "\n".join(lines),
        reply_markup=main_keyboard(),
    )


# ---------- Отмена действия ----------

async def cancel_handler(
    message: Message,
    state: FSMContext,
):
    await state.clear()

    await message.answer(
        "Действие отменено.",
        reply_markup=main_keyboard(),
    )


# ---------- Основная функция ----------

async def main():
    await init_db()

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())

    dp.message.register(start_handler, CommandStart())
    dp.message.register(cancel_handler, F.text == "Отмена")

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
        company_name_handler,
        CompanyStates.waiting_for_company_name,
    )

    dp.message.register(
        invite_code_handler,
        CompanyStates.waiting_for_invite_code,
    )

    print("Бот запущен!")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
