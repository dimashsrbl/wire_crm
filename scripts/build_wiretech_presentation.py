"""Сборка презентации WireFlow для руководства."""
from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
SCINS = ROOT / "scins"
LOGO = ROOT / "logo" / "wirelogo_transparent_white.png"
LOGO_DARK = ROOT / "logo" / "wirelogo_transparent.png"
OUT = ROOT / "WireTech_CRM_Presentation.pptx"

# Цвета WireTech
NAVY = RGBColor(0x0F, 0x17, 0x2A)
BLUE = RGBColor(0x3B, 0x82, 0xF6)
BLUE_DARK = RGBColor(0x1E, 0x40, 0xAF)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
SLATE = RGBColor(0x64, 0x74, 0x8B)
DARK_TEXT = RGBColor(0x1E, 0x29, 0x3B)
LIGHT_BG = RGBColor(0xF1, 0xF5, 0xF9)
ACCENT = RGBColor(0x22, 0xC5, 0x5E)

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)


def img(name: str) -> Path:
    path = SCINS / name
    if not path.exists():
        raise FileNotFoundError(path)
    return path


def set_slide_bg(slide, color: RGBColor) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def add_rect(slide, left, top, width, height, fill_color, line_color=None):
    shape = slide.shapes.add_shape(1, left, top, width, height)  # MSO_SHAPE.RECTANGLE
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill_color
    if line_color:
        shape.line.color.rgb = line_color
        shape.line.width = Pt(1)
    else:
        shape.line.fill.background()
    return shape


def add_text_box(slide, left, top, width, height, text, *, size=18, bold=False, color=DARK_TEXT, align=PP_ALIGN.LEFT):
    box = slide.shapes.add_textbox(left, top, width, height)
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.TOP
    p = tf.paragraphs[0]
    p.text = text
    p.font.size = Pt(size)
    p.font.bold = bold
    p.font.color.rgb = color
    p.alignment = align
    return box


def add_bullets(slide, left, top, width, height, items, *, size=16, color=DARK_TEXT, spacing=8):
    box = slide.shapes.add_textbox(left, top, width, height)
    tf = box.text_frame
    tf.word_wrap = True
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = item
        p.level = 0
        p.font.size = Pt(size)
        p.font.color.rgb = color
        p.space_after = Pt(spacing)
        p.bullet = True
    return box


def add_header_bar(slide, title: str, subtitle: str | None = None):
    add_rect(slide, Inches(0), Inches(0), SLIDE_W, Inches(1.05), NAVY)
    if LOGO_DARK.exists():
        slide.shapes.add_picture(str(LOGO_DARK), Inches(0.35), Inches(0.18), height=Inches(0.55))
    add_text_box(slide, Inches(1.6), Inches(0.22), Inches(10), Inches(0.5), title, size=26, bold=True, color=WHITE)
    if subtitle:
        add_text_box(slide, Inches(1.6), Inches(0.62), Inches(10), Inches(0.35), subtitle, size=12, color=RGBColor(0xCB, 0xD5, 0xE1))
    add_rect(slide, Inches(0), Inches(1.05), SLIDE_W, Inches(0.06), BLUE)


def add_footer(slide, text: str = "WireFlow · On-premise · Конфиденциально"):
    add_text_box(slide, Inches(0.4), Inches(7.1), Inches(12), Inches(0.3), text, size=9, color=SLATE, align=PP_ALIGN.CENTER)


def add_picture_fit(slide, path: Path, left, top, max_w, max_h):
    pic = slide.shapes.add_picture(str(path), left, top)
    ratio = min(max_w / pic.width, max_h / pic.height)
    pic.width = int(pic.width * ratio)
    pic.height = int(pic.height * ratio)
    pic.left = int(left + (max_w - pic.width) / 2)
    pic.top = int(top + (max_h - pic.height) / 2)
    return pic


def slide_title(prs: Presentation):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, NAVY)
    add_rect(slide, Inches(0), Inches(0), SLIDE_W, Inches(7.5), NAVY)
    add_rect(slide, Inches(0), Inches(5.8), SLIDE_W, Inches(1.7), BLUE_DARK)
    if LOGO.exists():
        slide.shapes.add_picture(str(LOGO), Inches(0.8), Inches(0.9), height=Inches(1.1))
    add_text_box(slide, Inches(0.8), Inches(2.3), Inches(11), Inches(1.2), "WireFlow", size=44, bold=True, color=WHITE)
    add_text_box(
        slide,
        Inches(0.8),
        Inches(3.35),
        Inches(11),
        Inches(0.8),
        "Единая платформа управления заявками, согласованиями и проектами",
        size=20,
        color=RGBColor(0xCB, 0xD5, 0xE1),
    )
    add_text_box(slide, Inches(0.8), Inches(6.05), Inches(11), Inches(0.5), "Презентация для руководства · 2026", size=14, color=WHITE)
    add_text_box(slide, Inches(0.8), Inches(6.45), Inches(11), Inches(0.4), "On-premise · Данные внутри компании", size=12, color=RGBColor(0xBF, 0xDB, 0xFE))
    if img("dashboard.png").exists():
        add_picture_fit(slide, img("dashboard.png"), Inches(7.2), Inches(1.5), Inches(5.6), Inches(4.0))


def slide_content_image(prs, title, bullets, image_name, subtitle=None, image_right=True):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, WHITE)
    add_header_bar(slide, title, subtitle)
    text_w = Inches(5.8) if image_right else Inches(12)
    text_left = Inches(0.5) if image_right else Inches(0.5)
    add_bullets(slide, text_left, Inches(1.35), text_w, Inches(5.5), bullets, size=15)
    if image_right:
        frame = add_rect(slide, Inches(6.6), Inches(1.3), Inches(6.4), Inches(5.55), LIGHT_BG, RGBColor(0xE2, 0xE8, 0xF0))
        frame.shadow.inherit = False
        add_picture_fit(slide, img(image_name), Inches(6.75), Inches(1.45), Inches(6.1), Inches(5.25))
    add_footer(slide)


def slide_two_images(prs, title, bullets, img1, img2, labels=None):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, WHITE)
    add_header_bar(slide, title)
    add_bullets(slide, Inches(0.5), Inches(1.35), Inches(12.3), Inches(1.5), bullets, size=14)
    w, h = Inches(6.1), Inches(4.6)
    y = Inches(3.0)
    for i, (name, label) in enumerate([(img1, labels[0] if labels else ""), (img2, labels[1] if labels else "")]):
        x = Inches(0.45 + i * 6.45)
        add_rect(slide, x, y, w, h + Inches(0.35), LIGHT_BG, RGBColor(0xE2, 0xE8, 0xF0))
        add_picture_fit(slide, img(name), x + Inches(0.1), y + Inches(0.1), w - Inches(0.2), h)
        if label:
            add_text_box(slide, x, y + h + Inches(0.08), w, Inches(0.3), label, size=11, bold=True, color=SLATE, align=PP_ALIGN.CENTER)
    add_footer(slide)


def slide_grid_four(prs, title, subtitle, images_labels):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, WHITE)
    add_header_bar(slide, title, subtitle)
    positions = [(0.45, 1.35), (6.75, 1.35), (0.45, 4.15), (6.75, 4.15)]
    w, h = Inches(6.1), Inches(2.55)
    for (x_in, y_in), (name, label) in zip(positions, images_labels):
        x, y = Inches(x_in), Inches(y_in)
        add_rect(slide, x, y, w, h + Inches(0.32), LIGHT_BG, RGBColor(0xE2, 0xE8, 0xF0))
        add_picture_fit(slide, img(name), x + Inches(0.08), y + Inches(0.08), w - Inches(0.16), h - Inches(0.05))
        add_text_box(slide, x, y + h, w, Inches(0.28), label, size=11, bold=True, color=BLUE_DARK, align=PP_ALIGN.CENTER)
    add_footer(slide)


def slide_text_only(prs, title, bullets, subtitle=None, highlight_box=None):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, WHITE)
    add_header_bar(slide, title, subtitle)
    add_bullets(slide, Inches(0.55), Inches(1.4), Inches(7.5), Inches(5.4), bullets, size=16)
    if highlight_box:
        box = add_rect(slide, Inches(8.3), Inches(1.5), Inches(4.6), Inches(5.2), RGBColor(0xEF, 0xF6, 0xFF), BLUE)
        tf = box.text_frame
        tf.word_wrap = True
        tf.margin_left = Pt(14)
        tf.margin_right = Pt(14)
        tf.margin_top = Pt(14)
        p = tf.paragraphs[0]
        p.text = highlight_box["title"]
        p.font.bold = True
        p.font.size = Pt(14)
        p.font.color.rgb = BLUE_DARK
        for line in highlight_box["lines"]:
            p2 = tf.add_paragraph()
            p2.text = line
            p2.font.size = Pt(12)
            p2.font.color.rgb = DARK_TEXT
            p2.space_before = Pt(8)
    add_footer(slide)


def slide_roadmap(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, WHITE)
    add_header_bar(slide, "Дорожная карта: цифровизация документооборота", "Следующий этап развития платформы")
    stages = [
        ("Сейчас", ACCENT, [
            "Заявки и согласования",
            "Проекты, этапы, задачи",
            "SLA, KPI, отчёты",
            "Чаты и уведомления",
        ]),
        ("Этап 2", BLUE, [
            "Модуль PR / закупок",
            "Шаблоны документов",
            "Маршруты согласования",
        ]),
        ("Этап 3", BLUE_DARK, [
            "ЭЦП (ECP)",
            "Подпись внутри CRM",
            "Архив подписанных версий",
        ]),
        ("Этап 4", NAVY, [
            "Интеграция e-gov",
            "Гос. цифровая подпись",
            "Полная автоматизация",
        ]),
    ]
    x0 = Inches(0.4)
    step = Inches(3.15)
    for i, (name, color, items) in enumerate(stages):
        x = x0 + step * i
        add_rect(slide, x, Inches(1.45), Inches(2.95), Inches(5.35), LIGHT_BG, RGBColor(0xE2, 0xE8, 0xF0))
        add_rect(slide, x, Inches(1.45), Inches(2.95), Inches(0.55), color)
        add_text_box(slide, x + Inches(0.15), Inches(1.52), Inches(2.6), Inches(0.4), name, size=14, bold=True, color=WHITE)
        add_bullets(slide, x + Inches(0.15), Inches(2.15), Inches(2.65), Inches(4.5), items, size=11)
        if i < len(stages) - 1:
            add_text_box(slide, x + Inches(2.95), Inches(3.6), Inches(0.25), Inches(0.4), "→", size=20, bold=True, color=SLATE)
    add_footer(slide)


def slide_architecture(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, WHITE)
    add_header_bar(slide, "Архитектура системы", "On-premise — всё внутри корпоративной сети")
    boxes = [
        (Inches(0.6), "Сотрудники", "Браузер · ПК · планшет"),
        (Inches(3.5), "WireFlow", "Заявки · Проекты · Чаты · SLA"),
        (Inches(6.4), "PostgreSQL", "База данных компании"),
        (Inches(9.3), "AI Platform", "Помощник по заявкам"),
    ]
    for x, title, sub in boxes:
        b = add_rect(slide, x, Inches(2.8), Inches(2.5), Inches(1.5), RGBColor(0xEF, 0xF6, 0xFF), BLUE)
        tf = b.text_frame
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = tf.paragraphs[0]
        p.text = title
        p.font.bold = True
        p.font.size = Pt(14)
        p.font.color.rgb = BLUE_DARK
        p.alignment = PP_ALIGN.CENTER
        p2 = tf.add_paragraph()
        p2.text = sub
        p2.font.size = Pt(10)
        p2.font.color.rgb = SLATE
        p2.alignment = PP_ALIGN.CENTER
    for x in [Inches(3.15), Inches(6.05), Inches(8.95)]:
        add_text_box(slide, x, Inches(3.35), Inches(0.4), Inches(0.4), "→", size=24, bold=True, color=BLUE, align=PP_ALIGN.CENTER)
    add_bullets(
        slide,
        Inches(0.6),
        Inches(4.8),
        Inches(12),
        Inches(2),
        [
            "Production: Windows Server + IIS + TLS (HTTPS)",
            "Резервное копирование БД и вложений",
            "Данные не передаются во внешние облака",
        ],
        size=14,
    )
    add_footer(slide)


def slide_roles_table(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, WHITE)
    add_header_bar(slide, "Роли и доступ", "Каждый видит только то, что нужно для работы")
    rows = [
        ("Сотрудник", "Свои заявки, задачи, проекты", "Создаёт заявки, выполняет поручения"),
        ("Начальник отдела", "Всё по отделу", "Назначает исполнителей, принимает работу"),
        ("Руководство", "Вся компания", "Дашборд, KPI, отчёты, эскалации"),
        ("Администратор", "Полный доступ", "Пользователи, SLA, аудит, настройки"),
    ]
    y = Inches(1.45)
    headers = ["Роль", "Что видит", "Что делает"]
    col_w = [Inches(2.2), Inches(4.5), Inches(5.8)]
    x = Inches(0.45)
    for j, (h, w) in enumerate(zip(headers, col_w)):
        add_rect(slide, x, y, w, Inches(0.45), BLUE_DARK)
        add_text_box(slide, x + Inches(0.1), y + Inches(0.06), w, Inches(0.35), h, size=11, bold=True, color=WHITE)
        x += w
    y += Inches(0.45)
    for i, row in enumerate(rows):
        bg = WHITE if i % 2 else LIGHT_BG
        x = Inches(0.45)
        for cell, w in zip(row, col_w):
            add_rect(slide, x, y, w, Inches(0.72), bg, RGBColor(0xE2, 0xE8, 0xF0))
            add_text_box(slide, x + Inches(0.1), y + Inches(0.12), w - Inches(0.15), Inches(0.55), cell, size=11, color=DARK_TEXT)
            x += w
        y += Inches(0.72)
    if img("inside.png").exists():
        add_picture_fit(slide, img("inside.png"), Inches(8.8), Inches(4.5), Inches(4.1), Inches(2.4))
    add_footer(slide)


def slide_summary(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, NAVY)
    add_rect(slide, Inches(0), Inches(0), SLIDE_W, SLIDE_H, NAVY)
    if LOGO.exists():
        slide.shapes.add_picture(str(LOGO), Inches(0.7), Inches(0.5), height=Inches(0.7))
    add_text_box(slide, Inches(0.7), Inches(1.5), Inches(6), Inches(0.8), "Итоги", size=36, bold=True, color=WHITE)
    add_bullets(
        slide,
        Inches(0.7),
        Inches(2.4),
        Inches(6.2),
        Inches(3.5),
        [
            "Единая CRM для заявок, проектов и коммуникаций",
            "Контроль сроков, SLA и прозрачный аудит",
            "On-premise — данные внутри компании",
            "Готова к production-развёртыванию",
            "Дорожная карта: ЭЦП и e-gov",
        ],
        size=15,
        color=RGBColor(0xE2, 0xE8, 0xF0),
    )
    add_rect(slide, Inches(7.2), Inches(1.4), Inches(5.7), Inches(5.5), RGBColor(0x1E, 0x3A, 0x5F))
    add_text_box(slide, Inches(7.5), Inches(1.65), Inches(5.2), Inches(0.5), "Следующие шаги", size=18, bold=True, color=WHITE)
    add_bullets(
        slide,
        Inches(7.5),
        Inches(2.2),
        Inches(5.2),
        Inches(4),
        [
            "Пилот на 1–2 отделах",
            "Назначить ответственного за внедрение",
            "Развёртывание на сервере (IIS + TLS)",
            "Утвердить roadmap ЭЦП / e-gov",
        ],
        size=14,
        color=RGBColor(0xBF, 0xDB, 0xFE),
    )
    add_text_box(slide, Inches(0.7), Inches(6.6), Inches(12), Inches(0.4), "Демонстрация на реальных сценариях · WireTech 2026", size=12, color=SLATE, align=PP_ALIGN.CENTER)


def build():
    prs = Presentation()
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H

    slide_title(prs)

    slide_text_only(
        prs,
        "Зачем нужна CRM",
        [
            "Заявки теряются в мессенджерах и устных поручениях",
            "Непонятно: кто отвечает, на каком этапе, есть ли просрочка",
            "Межотдельные задачи не видны руководству целиком",
            "Нет единого журнала: кто, когда и что согласовал",
        ],
        highlight_box={
            "title": "Решение",
            "lines": [
                "Один вход — все процессы",
                "Фиксированные маршруты",
                "Полная прозрачность",
            ],
        },
    )

    slide_roles_table(prs)
    slide_architecture(prs)

    slide_content_image(
        prs,
        "Безопасность и контроль",
        [
            "Роли и права доступа по отделам",
            "Журнал аудита — каждое действие фиксируется",
            "SLA — автоматический контроль сроков",
            "Защита: CSRF, rate limit, проверка файлов",
            "Резервное копирование БД и вложений",
        ],
        "audit.png",
    )

    slide_content_image(
        prs,
        "Заявки — единый формат поручений",
        [
            "Любое поручение = заявка с уникальным номером",
            "Типы заявок: закуп, конструкторская, бухгалтерия…",
            "Назначение: весь отдел или конкретный сотрудник",
            "Приоритет, срок, описание, вложения",
        ],
        "new_zayavka.png",
    )

    slide_content_image(
        prs,
        "Жизненный цикл заявки",
        [
            "Черновик → Отправлена → Принята → В работе",
            "Проверка → Закрыта / На доработке / Отклонена",
            "Этапы согласования (stages) для сложных маршрутов",
            "Комментарии, чек-лист, наблюдатели, история",
        ],
        "zayavka.png",
    )

    slide_content_image(
        prs,
        "Карточка заявки — всё в одном месте",
        [
            "Переписка и комментарии по задаче",
            "Вложения и файлы",
            "Делегирование и связанные заявки",
            "Назначение исполнителя и сроков",
        ],
        "zayavka2.png",
    )

    slide_grid_four(
        prs,
        "Рабочие представления",
        "Как сотрудник и руководитель работают каждый день",
        [
            ("inside.png", "Входящие"),
            ("dashboard.png", "Дашборд"),
            ("calendar.png", "Календарь"),
            ("rename.png", "Kanban"),
        ],
    )

    slide_content_image(
        prs,
        "SLA — контроль сроков",
        [
            "Нормативный срок для каждого типа заявки",
            "Автоматическое отслеживание: 75% / 100% / 150%",
            "Просрочки в отчётах и уведомлениях",
            "Настройка правил администратором",
        ],
        "sla.png",
    )

    slide_content_image(
        prs,
        "Коммуникации",
        [
            "Общий чат компании",
            "Чаты отделов и личные сообщения",
            "Чат по конкретной заявке",
            "Уведомления о новых задачах и просрочках",
        ],
        "chats.png",
    )

    slide_two_images(
        prs,
        "Личная работа и уведомления",
        ["Личный планировщик — задачи и напоминания", "Центр уведомлений — ничего не пропустить"],
        "my_tasks.png",
        "uvedomleniya.png",
        ["Мои задачи", "Уведомления"],
    )

    slide_content_image(
        prs,
        "Модуль «Проекты»",
        [
            "Долгосрочные инициативы: недели и месяцы",
            "Внутриотдельные и межотдельные проекты",
            "Команда, роли, прогресс, приоритет",
            "Пример: «Дроны», модернизация, новый продукт",
        ],
        "projects.png",
    )

    slide_two_images(
        prs,
        "Этапы и задачи проекта",
        ["Timeline этапов с полным CRUD", "Kanban задач с привязкой к этапам"],
        "etapi_project.png",
        "task_in_proj.png",
        ["Этапы", "Задачи"],
    )

    slide_two_images(
        prs,
        "Проект и операционная работа",
        ["Заявки создаются из проекта — сразу привязаны", "Команда проекта и роли участников"],
        "zayavki_project.png",
        "team_project.png",
        ["Заявки проекта", "Команда"],
    )

    slide_content_image(
        prs,
        "Доска обсуждений проекта",
        [
            "Каждый участник публикует посты",
            "Комментарии и ответы под записями",
            "Автор, время, история обсуждений",
            "Системные события — отдельным блоком",
        ],
        "board_project.png",
    )

    slide_two_images(
        prs,
        "Аналитика для руководства",
        ["KPI по сотрудникам: нагрузка, просрочки", "Отчёты: SLA, эскалации, экспорт CSV"],
        "kpi.png",
        "otchet.png",
        ["KPI", "Отчёты"],
    )

    slide_grid_four(
        prs,
        "Администрирование",
        "Настройка системы без программиста",
        [
            ("users.png", "Пользователи"),
            ("otdeli.png", "Отделы"),
            ("types.png", "Типы заявок"),
            ("naznazhenie.png", "Назначение"),
        ],
    )

    slide_content_image(
        prs,
        "Архив и профиль",
        [
            "Архив закрытых заявок с поиском",
            "Лента активности по компании",
            "Профиль сотрудника",
            "52+ автоматических тестов, миграции БД",
        ],
        "archive.png",
    )

    slide_text_only(
        prs,
        "Готовность к production",
        [
            "✅ Все основные модули реализованы",
            "✅ Миграции БД (Alembic), автотесты",
            "✅ Runbook: backup, restore, мониторинг",
            "✅ Репозиторий на GitHub",
            "⏳ Установка на Windows Server + TLS",
            "⏳ Финальный cutover на production",
        ],
        subtitle="Текущий статус развёртывания",
    )

    slide_roadmap(prs)
    slide_summary(prs)

    prs.save(OUT)
    print(f"Saved: {OUT} ({len(prs.slides)} slides)")


if __name__ == "__main__":
    build()
