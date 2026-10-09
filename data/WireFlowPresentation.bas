Attribute VB_Name = "WireFlowDeck"
Option Explicit

' Alt+F11 → Файл → Импорт → этот файл → F5 на CreateWireFlowDeck
' Либо вставить модуль и вставить код целиком, курсор внутри процедуры, F5.

Private Ink As Long, Paper As Long, Card As Long, Blue As Long
Private Muted As Long, White As Long, LineC As Long, Soft As Long

Public Sub CreateWireFlowDeck()
    Dim pres As Presentation
    InitColors
    Set pres = Application.Presentations.Add(msoTrue)
    pres.PageSetup.SlideWidth = 960
    pres.PageSetup.SlideHeight = 540
    ClearSlides pres

    TitleSlide pres
    WhySlide pres
    RolesSlide pres
    DeptsSlide pres
    SectionSlide pres, "01", "Одно правило", "Любой документ идёт одним и тем же путём."
    RuleSlide pres
    EverydaySlide pres
    SectionSlide pres, "02", "Документы", "Кто создаёт, кто подписывает, чем заканчивается."
    AckSlide pres
    ScanSlide pres
    PrSlide pres
    MoneySlide pres
    NcrSlide pres
    RwSlide pres
    WhSlide pres
    MrSlide pres
    DrSlide pres
    DwgSlide pres
    GateSlide pres
    RestSlide pres
    SectionSlide pres, "03", "Кто что делает", "Утром каждый открывает свое место в цепочке."
    LeadsSlide pres
    MorningSlide pres
    EndSlide pres

    If pres.Slides.Count > 0 Then pres.Slides(1).Select
    MsgBox "Готово: " & pres.Slides.Count & " слайдов.", vbInformation, "WireFlow"
End Sub

Private Sub InitColors()
    Ink = RGB(16, 17, 20)
    Paper = RGB(243, 241, 236)
    Card = RGB(255, 255, 255)
    Blue = RGB(37, 84, 255)
    Muted = RGB(96, 102, 112)
    White = RGB(255, 255, 255)
    LineC = RGB(226, 222, 214)
    Soft = RGB(232, 236, 255)
End Sub

Private Sub ClearSlides(pres As Presentation)
    Dim i As Long
    For i = pres.Slides.Count To 1 Step -1
        pres.Slides(i).Delete
    Next i
End Sub

Private Function NewSlide(pres As Presentation, dark As Boolean) As Slide
    Dim sld As Slide
    Set sld = pres.Slides.Add(pres.Slides.Count + 1, ppLayoutBlank)
    sld.FollowMasterBackground = msoFalse
    sld.Background.Fill.ForeColor.RGB = IIf(dark, Ink, Paper)
    If Not dark Then
        Dim rail As Shape
        Set rail = sld.Shapes.AddShape(msoShapeRectangle, 0, 0, 8, 540)
        rail.Fill.ForeColor.RGB = Blue
        rail.Line.Visible = msoFalse
    End If
    Foot sld, pres.Slides.Count, dark
    Set NewSlide = sld
End Function

Private Sub Foot(sld As Slide, n As Long, dark As Boolean)
    Dim col As Long
    col = IIf(dark, RGB(150, 154, 164), Muted)
    Txt sld, 40, 508, 400, 18, "WireFlow", 11, False, col, ppAlignLeft
    Txt sld, 800, 508, 116, 18, Format(n, "00"), 11, False, col, ppAlignRight
End Sub

Private Function Txt(sld As Slide, x As Single, y As Single, w As Single, h As Single, _
    s As String, sz As Single, bold As Boolean, col As Long, _
    Optional align As PpParagraphAlignment = ppAlignLeft) As Shape
    Dim sh As Shape
    Set sh = sld.Shapes.AddTextbox(msoTextOrientationHorizontal, x, y, w, h)
    sh.Line.Visible = msoFalse
    sh.Fill.Visible = msoFalse
    With sh.TextFrame
        .WordWrap = msoTrue
        .AutoSize = ppAutoSizeNone
        .MarginLeft = 0
        .MarginRight = 0
        .MarginTop = 0
        .MarginBottom = 0
        .VerticalAnchor = msoAnchorTop
    End With
    With sh.TextFrame.TextRange
        .Text = s
        .Font.Name = "Segoe UI"
        .Font.Size = sz
        .Font.Bold = bold
        .Font.Color.RGB = col
        .ParagraphFormat.Alignment = align
    End With
    Set Txt = sh
End Function

Private Function Box(sld As Slide, x As Single, y As Single, w As Single, h As Single, fill As Long) As Shape
    Dim sh As Shape
    Set sh = sld.Shapes.AddShape(msoShapeRoundedRectangle, x, y, w, h)
    sh.Adjustments(1) = 0.12
    sh.Fill.ForeColor.RGB = fill
    sh.Line.Visible = msoFalse
    sh.Shadow.Visible = msoTrue
    sh.Shadow.Transparency = 0.88
    sh.Shadow.OffsetX = 0
    sh.Shadow.OffsetY = 3
    sh.Shadow.Blur = 10
    Set Box = sh
End Function

Private Sub Kicker(sld As Slide, s As String)
    Txt sld, 40, 26, 860, 16, UCase$(s), 11, True, Blue, ppAlignLeft
End Sub

Private Sub H1(sld As Slide, s As String)
    Txt sld, 40, 46, 860, 46, s, 30, True, Ink, ppAlignLeft
End Sub

Private Sub Pills(sld As Slide, y As Single, csv As String)
    Dim parts() As String, i As Long, n As Long
    Dim gap As Single, w As Single, x As Single, sh As Shape
    parts = Split(csv, "|")
    n = UBound(parts) - LBound(parts) + 1
    gap = 8
    w = (872 - gap * (n - 1)) / n
    x = 44
    Dim sz As Single
    sz = IIf(n > 6, 11, 13)
    For i = LBound(parts) To UBound(parts)
        Set sh = Box(sld, x, y, w, 52, IIf(i = UBound(parts), Blue, Card))
        Txt sld, x + 6, y + 16, w - 12, 24, Trim$(parts(i)), sz, True, _
            IIf(i = UBound(parts), White, Ink), ppAlignCenter
        x = x + w + gap
    Next i
End Sub

Private Sub TitleSlide(pres As Presentation)
    Dim sld As Slide, bar As Shape
    Set sld = NewSlide(pres, True)
    Set bar = sld.Shapes.AddShape(msoShapeRectangle, 44, 168, 42, 5)
    bar.Fill.ForeColor.RGB = Blue
    bar.Line.Visible = msoFalse
    Txt sld, 44, 128, 500, 22, "WIRETECH", 13, True, Blue, ppAlignLeft
    Txt sld, 44, 186, 820, 80, "WireFlow", 60, True, White, ppAlignLeft
    Txt sld, 44, 278, 640, 70, "Документы завода в одной цепочке:" & vbCrLf & _
        "кто создал, у кого сейчас, чем закрыли.", 20, False, RGB(196, 198, 206), ppAlignLeft
    Txt sld, 44, 430, 700, 24, "ОТК   ·   Цех   ·   Конструкторы   ·   Закуп   ·   Склад   ·   Офис", 14, False, RGB(150, 154, 164), ppAlignLeft
End Sub

Private Sub WhySlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    Kicker sld, "Зачем система"
    H1 sld, "Бланк больше не теряется между столами"
    Card3 sld, 44, 150, "01", "Номер", "У NCR, переделки, закупки, листа ознакомления и остальных форм есть свой номер."
    Card3 sld, 340, 150, "02", "Держатель", "В статусе видно, у кого документ сейчас и какой шаг следующий."
    Card3 sld, 636, 150, "03", "Word", "Бланк скачивается в том виде, в каком его подписывают на бумаге."
End Sub

Private Sub Card3(sld As Slide, x As Single, y As Single, num As String, title As String, body As String)
    Box sld, x, y, 280, 250, Card
    Txt sld, x + 22, y + 22, 230, 20, num, 13, True, Blue, ppAlignLeft
    Txt sld, x + 22, y + 58, 230, 40, title, 24, True, Ink, ppAlignLeft
    Txt sld, x + 22, y + 112, 236, 110, body, 15, False, Muted, ppAlignLeft
End Sub

Private Sub RolesSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    Kicker sld, "Доступ и должность"
    H1 sld, "Роль открывает меню. Должность ставит в цепочку."
    Box sld, 44, 140, 420, 320, Card
    Txt sld, 68, 162, 370, 24, "Роль в системе", 18, True, Ink, ppAlignLeft
    Txt sld, 68, 204, 370, 220, "Сотрудник" & vbCrLf & "Руководитель отдела" & vbCrLf & _
        "Руководство" & vbCrLf & "Администратор", 18, False, Ink, ppAlignLeft
    Box sld, 488, 140, 428, 320, Card
    Txt sld, 512, 162, 380, 24, "Должность в маршруте", 18, True, Ink, ppAlignLeft
    Txt sld, 512, 204, 380, 230, "Технолог, глава ОТК, инженер ОТК" & vbCrLf & _
        "Проджект-менеджер, техдиректор" & vbCrLf & "Начальник цеха, мастер" & vbCrLf & _
        "Конструктор, конфигуратор" & vbCrLf & "Закуп, бухгалтерия, логистика, склад" & vbCrLf & _
        "Офис-менеджер", 16, False, Ink, ppAlignLeft
End Sub

Private Sub DeptsSlide(pres As Presentation)
    Dim sld As Slide
    Dim names As Variant, notes As Variant
    Dim i As Long, col As Long, row As Long
    Dim x As Single, y As Single
    names = Array("ОТК", "Технологи", "Цех", "Склад", "Конструкторы", "Конфигуратор", _
        "ПМ", "Закуп", "Логистика", "Бухгалтерия", "Офис", "Руководство")
    notes = Array("NCR и подпись", "Переделка и ПЗ", "Выполнение", "Выдача", _
        "КТД и чертежи", "Приёмка в конце", "Согласование", "Заявка и КП", _
        "Поставка", "Оплата", "Ознакомление", "Сроки и архив")
    Set sld = NewSlide(pres, False)
    Kicker sld, "Отделы"
    H1 sld, "Каждый отдел входит в свои документы"
    For i = 0 To 11
        col = i Mod 4
        row = i \ 4
        x = 44 + col * 226
        y = 140 + row * 112
        Box sld, x, y, 214, 100, Card
        Txt sld, x + 16, y + 18, 182, 28, CStr(names(i)), 16, True, Ink, ppAlignLeft
        Txt sld, x + 16, y + 52, 182, 28, CStr(notes(i)), 13, False, Muted, ppAlignLeft
    Next i
End Sub

Private Sub SectionSlide(pres As Presentation, num As String, title As String, subTitle As String)
    Dim sld As Slide, bar As Shape
    Set sld = NewSlide(pres, True)
    Set bar = sld.Shapes.AddShape(msoShapeRectangle, 44, 200, 42, 5)
    bar.Fill.ForeColor.RGB = Blue
    bar.Line.Visible = msoFalse
    Txt sld, 44, 160, 200, 22, num, 14, True, Blue, ppAlignLeft
    Txt sld, 44, 220, 800, 70, title, 44, True, White, ppAlignLeft
    Txt sld, 44, 310, 700, 40, subTitle, 18, False, RGB(196, 198, 206), ppAlignLeft
End Sub

Private Sub RuleSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    Kicker sld, "Как идёт документ"
    H1 sld, "Черновик, цепочка, закрытие"
    Pills sld, 140, "Черновик|Согласование|Подпись или скан|Закрыто"
    Box sld, 44, 220, 872, 250, Card
    Txt sld, 68, 244, 820, 200, _
        "Пока документ у следующего человека, автор его не переписывает." & vbCrLf & vbCrLf & _
        "Нужна правка уже отправленного — запрос на редактирование." & vbCrLf & _
        "Нужно убрать — запрос на удаление. Решает администратор." & vbCrLf & vbCrLf & _
        "Рядом с карточкой всегда чат и история.", 18, False, Ink, ppAlignLeft
End Sub

Private Sub EverydaySlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    Kicker sld, "Общее для всех"
    H1 sld, "Что открывает каждый сотрудник"
    Mini sld, 44, 140, "Дашборд", "Свои документы и то, что ждёт решения."
    Mini sld, 340, 140, "Уведомления", "Вас поставили в цепочку или просят подпись."
    Mini sld, 636, 140, "Сообщения", "Переписка по документу, не в личной почте."
    Mini sld, 44, 300, "Мои задачи", "Личный список, рядом с рабочими бланками."
    Mini sld, 340, 300, "Проекты", "Задачи отделов по проекту."
    Mini sld, 636, 300, "Конференц-зал", "Бронь переговорки."
End Sub

Private Sub Mini(sld As Slide, x As Single, y As Single, title As String, body As String)
    Box sld, x, y, 280, 140, Card
    Txt sld, x + 18, y + 18, 244, 28, title, 16, True, Ink, ppAlignLeft
    Txt sld, x + 18, y + 54, 244, 68, body, 14, False, Muted, ppAlignLeft
End Sub

Private Sub DocHead(sld As Slide, kicker As String, title As String)
    Kicker sld, kicker
    H1 sld, title
End Sub

Private Sub AckSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "Офис", "Ознакомление с приказом"
    Pills sld, 130, "Черновик|На ознакомлении|Закрыто"
    TwoCol sld, _
        "Офис-менеджер", "Пишет заголовок сам: приказ, допсоглашение или другой документ. У каждого сотрудника указывает должность. При необходимости прикладывает файл и отправляет.", _
        "Сотрудник", "Открывает уведомление, смотрит файл и ставит подпись. Когда подписали все, офис скачивает общий Word."
End Sub

Private Sub ScanSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "Офис и техдиректор", "Бумажная подпись возвращается сканом"
    Txt sld, 44, 120, 860, 40, "Так закрывается шаг техдиректора в трёх документах.", 16, False, Muted, ppAlignLeft
    StepCard sld, 44, 180, "1", "Скачать", "Инициатор скачивает Word."
    StepCard sld, 340, 180, "2", "Подписать", "Техдиректор подписывает бумагу."
    StepCard sld, 636, 180, "3", "Загрузить", "Скан кладут обратно в карточку. Без скана цепочка дальше не идёт."
    Txt sld, 44, 430, 860, 40, "Переделка   ·   Производственное задание   ·   Заявка на изменение КТД", 16, True, Ink, ppAlignLeft
End Sub

Private Sub StepCard(sld As Slide, x As Single, y As Single, num As String, title As String, body As String)
    Box sld, x, y, 280, 210, Card
    Txt sld, x + 20, y + 18, 60, 28, num, 20, True, Blue, ppAlignLeft
    Txt sld, x + 20, y + 58, 240, 32, title, 20, True, Ink, ppAlignLeft
    Txt sld, x + 20, y + 100, 240, 80, body, 14, False, Muted, ppAlignLeft
End Sub

Private Sub TwoCol(sld As Slide, t1 As String, b1 As String, t2 As String, b2 As String)
    Box sld, 44, 210, 424, 250, Card
    Txt sld, 68, 232, 380, 28, t1, 18, True, Ink, ppAlignLeft
    Txt sld, 68, 274, 376, 160, b1, 15, False, Muted, ppAlignLeft
    Box sld, 492, 210, 424, 250, Card
    Txt sld, 516, 232, 380, 28, t2, 18, True, Ink, ppAlignLeft
    Txt sld, 516, 274, 376, 160, b2, 15, False, Muted, ppAlignLeft
End Sub

Private Sub PrSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "Закуп", "Заявка на закуп"
    Pills sld, 130, "Заявка|Согласование|КП и закуп|Оплата"
    Txt sld, 44, 210, 872, 120, "Инициатор заполняет позиции, проект и руководителя. В цепочку можно добавить своих согласующих: должность подставляется из профиля." & vbCrLf & vbCrLf & _
        "Дальше закуп ведёт коммерческие предложения. Офис-менеджер прикладывает скан подписей, когда маршрут этого требует.", 16, False, Ink, ppAlignLeft
    Box sld, 44, 360, 872, 110, Soft
    Txt sld, 68, 384, 820, 70, "Закуп не придумывает потребность. Он проводит уже созданную и согласованную заявку.", 18, True, Ink, ppAlignLeft
End Sub

Private Sub MoneySlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "Бухгалтерия и логистика", "Оплата и поставка живут на той же заявке"
    TwoCol sld, _
        "Бухгалтерия", "Видит платежи по заявке: что отправлено и что оплачено. Заявку не создаёт.", _
        "Логистика", "Ведёт позиции после оплаты до поставки. Тоже работает внутри уже согласованного PR."
End Sub

Private Sub NcrSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "ОТК", "Несоответствие, NCR"
    Pills sld, 130, "Технолог|Работа технологов|Закрытие ОТК|Закрыт"
    Txt sld, 44, 220, 872, 100, "Фиксируют, где нашли дефект, какое изделие и в чём несоответствие. Из NCR можно открыть переделку: дефект и работа по нему связаны номером.", 18, False, Ink, ppAlignLeft
End Sub

Private Sub RwSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "Технологи и цех", "Переделка"
    Txt sld, 44, 112, 870, 36, "Технолог пишет причину, что изменить, и строки мероприятий: действие, чертёж, деталь, количество.", 15, False, Muted, ppAlignLeft
    Pills sld, 168, "Глава ОТК|ПМ|Скан техдира|Нач. цеха|Мастер|ОТК|Закрыто"
    Box sld, 44, 250, 872, 210, Card
    Txt sld, 68, 274, 820, 160, "Мастер отмечает выполнение по каждой строке и при необходимости запрашивает материалы на склад." & vbCrLf & vbCrLf & _
        "Инженер ОТК подписывает строки. Пока подписи нет, переделка не закрыта." & vbCrLf & vbCrLf & _
        "Длинный текст мероприятия в Word не обрезается: строка растёт по высоте.", 16, False, Ink, ppAlignLeft
End Sub

Private Sub WhSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "Склад", "Выдача по запросу цеха"
    Pills sld, 150, "Ожидает склад|Выдано"
    TwoCol sld, _
        "Откуда приходит", "Из переделки или из производственного задания. Состав пишет цех, не склад.", _
        "Что делает склад", "Начальник склада выдаёт и закрывает запрос. Состав запроса он не придумывает."
End Sub

Private Sub MrSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "Технологи и цех", "Производственное задание"
    Pills sld, 140, "Черновик|Согласование|Скан техдира|Закрыто"
    Txt sld, 44, 230, 872, 140, "Две категории: для цеха и технологический запас." & vbCrLf & vbCrLf & _
        "Согласуют проджект-менеджер, инженер ОТК и начальник цеха. После скана техдиректора задание закрывается, и цех может запросить склад.", 18, False, Ink, ppAlignLeft
End Sub

Private Sub DrSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "Конструкторы", "Заявка на изменение КТД"
    Pills sld, 120, "ПМ|Скан|Назначение|PDF|Ведущий|Технолог|Конфигуратор|Закрыто"
    Txt sld, 44, 210, 872, 200, "Старший конструктор назначает ответственного. Ответственный заполняет изменение и кладёт PDF." & vbCrLf & vbCrLf & _
        "Дальше ведущий конструктор, подтверждение технолога и конфигуратор. Без конфигуратора пакет не закрыт.", 18, False, Ink, ppAlignLeft
End Sub

Private Sub DwgSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "Конструкторы", "Чертёж и red line"
    Box sld, 44, 140, 424, 320, Card
    Txt sld, 68, 164, 380, 28, "Чертёж", 22, True, Ink, ppAlignLeft
    Txt sld, 68, 214, 376, 200, "Ведущий конструктор" & vbCrLf & "Технолог" & vbCrLf & "Конфигуратор" & vbCrLf & vbCrLf & "Статус в конце: принято.", 18, False, Ink, ppAlignLeft
    Box sld, 492, 140, 424, 320, Card
    Txt sld, 516, 164, 380, 28, "Red line", 22, True, Ink, ppAlignLeft
    Txt sld, 516, 214, 376, 200, "Ведущий конструктор" & vbCrLf & "Конфигуратор" & vbCrLf & vbCrLf & "Короче, чем изменение КТД: отметка на чертеже, не полный пакет.", 18, False, Ink, ppAlignLeft
End Sub

Private Sub GateSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    DocHead sld, "Конфигуратор и ПМ", "Две разные точки входа"
    TwoCol sld, _
        "Конфигуратор", "Стоит в конце. Чертёж, red line и изменение КТД закрываются только после его приёмки.", _
        "Проджект-менеджер", "Согласует переделку, производственное задание и изменение КТД. Подтверждает, что работа по проекту нужна. Мероприятия и склад не заполняет."
End Sub

Private Sub RestSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    Kicker sld, "Рядом с бланками"
    H1 sld, "Ещё четыре контура"
    Mini sld, 44, 140, "Техподдержка", "Любой сотрудник пишет обращение. Это не производственный бланк."
    Mini sld, 340, 140, "Комплектация", "Состав изделия по проектам."
    Mini sld, 636, 140, "Партнёры", "Поставщики и контакты для закупки."
    Mini sld, 44, 300, "Регистры", "Журналы NCR и переделок. Номер в журнале совпадает с номером документа."
    Mini sld, 340, 300, "Проекты", "Задачи отделов, не путать с производственным заданием."
    Mini sld, 636, 300, "Профиль", "Здесь лежит должность. Из неё она попадает в маршруты закупки."
End Sub

Private Sub LeadsSlide(pres As Presentation)
    Dim sld As Slide
    Set sld = NewSlide(pres, False)
    Kicker sld, "Руководители"
    H1 sld, "Смотреть очередь, а не каждую строку"
    StepCard sld, 44, 150, "1", "Руководитель отдела", "Канбан своего потока, нагрузка отдела и календарь. Видно, где застряло."
    StepCard sld, 340, 150, "2", "Руководство", "Статистика, архив, KPI и отчёты. Плюс подпись техдиректора на бумаге там, где она нужна."
    StepCard sld, 636, 150, "3", "Администратор", "Люди, отделы, должности, маршруты, SLA. Правка и удаление уже отправленного документа — только через него."
End Sub

Private Sub MorningSlide(pres As Presentation)
    Dim sld As Slide
    Dim who As Variant, what As Variant
    Dim i As Long, col As Long, row As Long
    Dim x As Single, y As Single
    who = Array("Сотрудник", "Офис-менеджер", "Технолог", "ОТК", "Проджект-менеджер", "Цех", _
        "Конструктор", "Конфигуратор", "Закуп", "Склад", "Руководитель", "Администратор")
    what = Array("Подписать ознакомление или свою задачу", "Новый лист или скан техдиректора", _
        "Черновик NCR, переделки, ПЗ", "Назначить, согласовать, подписать", _
        "Согласовать или вернуть", "Отметить выполнение, запросить склад", _
        "КТД, чертёж, red line", "Принять в конце цепочки", _
        "КП, оплата, поставка вместе с бухгалтерией", "Выдать по запросу", _
        "Канбан и нагрузка отдела", "Люди, должности, правки")
    Set sld = NewSlide(pres, False)
    Kicker sld, "Утро"
    H1 sld, "Куда заходит каждая роль"
    For i = 0 To 11
        col = i Mod 3
        row = i \ 3
        x = 44 + col * 300
        y = 118 + row * 92
        Box sld, x, y, 288, 84, Card
        Txt sld, x + 14, y + 10, 260, 22, CStr(who(i)), 14, True, Ink, ppAlignLeft
        Txt sld, x + 14, y + 36, 260, 38, CStr(what(i)), 12, False, Muted, ppAlignLeft
    Next i
End Sub

Private Sub EndSlide(pres As Presentation)
    Dim sld As Slide, bar As Shape
    Set sld = NewSlide(pres, True)
    Set bar = sld.Shapes.AddShape(msoShapeRectangle, 44, 176, 42, 5)
    bar.Fill.ForeColor.RGB = Blue
    bar.Line.Visible = msoFalse
    Txt sld, 44, 200, 860, 120, "Документ всегда" & vbCrLf & "у конкретного человека.", 40, True, White, ppAlignLeft
    Txt sld, 44, 360, 760, 70, "Статус показывает следующий шаг. Word и подпись остаются. Система показывает, у кого бланк и когда он закрыт.", 18, False, RGB(196, 198, 206), ppAlignLeft
End Sub
