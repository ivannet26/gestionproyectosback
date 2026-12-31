from collections import Counter
from datetime import date
from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas

from .gantt_export import GanttDependency, GanttExport
from .gantt_layout import (
    BOLD,
    COLUMNS,
    FONT,
    GRID,
    HEADER,
    HEIGHT,
    LEFT,
    LINE,
    MARGIN,
    MISSING,
    NAME_SIZE,
    PADDING,
    RIGHT,
    STATE_GAP,
    STATE_OFFSET,
    TITLE_LINE,
    TITLE_SIZE,
    WIDTH,
    Layout,
    Period,
    Row,
    date_label,
    plan_document,
    wrap,
)

INK = HexColor("#172D40")
SLATE = HexColor("#465E70")
TEAL = HexColor("#006F72")
RED = HexColor("#B83E36")
RULE = HexColor("#CAD6DD")
INNER = HexColor("#E0E8ED")
WASH = HexColor("#EDF4F6")
FAINT = HexColor("#F8FAFC")
LEGEND_SIZE = 8.5
BAR_HEIGHT = 9
MIN_BAR = 1.6
ARROW_GAP = 1.5
ELBOW = 7
LINK_WIDTH = 0.9
WHITE = HexColor("#FFFFFF")
STATES = {
    "NO_INICIADO": ("No iniciado", HexColor("#738294")),
    "ACTIVO": ("Activo", HexColor("#2876BC")),
    "CERRADO": ("Cerrado", HexColor("#128269")),
    None: ("Sin categoría", HexColor("#715997")),
}
LABELS = ("EDT", "Actividad / estado", "Duración", "Inicio", "Fin", "Responsables", "Predecesoras")


def _text(pdf, x, y, value, size=8, font=FONT, color=INK, align="left"):
    pdf.setFont(font, size)
    pdf.setFillColor(color)
    if align == "right":
        pdf.drawRightString(x, y, value)
    elif align == "center":
        pdf.drawCentredString(x, y, value)
    else:
        pdf.drawString(x, y, value)


def _line(pdf, x, y, end_x, end_y, color=RULE, width=0.4):
    pdf.setStrokeColor(color)
    pdf.setLineWidth(width)
    pdf.line(x, y, end_x, end_y)


def _fill(pdf, x, y, width, height, color):
    pdf.setFillColor(color)
    pdf.rect(x, y, width, height, stroke=0, fill=1)


def _arrow(pdf, x, y, direction, color, size=4):
    path = pdf.beginPath()
    path.moveTo(x, y)
    path.lineTo(x - direction * size, y + size * 0.65)
    path.lineTo(x - direction * size, y - size * 0.65)
    path.close()
    pdf.setFillColor(color)
    pdf.drawPath(path, stroke=0, fill=1)


def _heading(pdf: Canvas, report: GanttExport, layout: Layout, today: date, period: Period | None, context: str):
    top = HEIGHT - MARGIN
    _text(pdf, MARGIN, top - 8, "GM INGENIEROS Y CONSULTORES", 9, BOLD, TEAL)
    _text(pdf, RIGHT, top - 8, f"Generado el {date_label(today)}", 9, FONT, SLATE, "right")
    for i, line in enumerate(layout.title):
        _text(pdf, MARGIN, top - 29 - i * TITLE_LINE, line, TITLE_SIZE, BOLD)
    _text(pdf, RIGHT, top - 29, "Diagrama de Gantt", TITLE_SIZE, BOLD, INK, "right")

    table = layout.top + HEADER
    _line(pdf, MARGIN, table + 32, RIGHT, table + 32)
    y = table + (19 if context else 13)
    advance = MISSING if report.gantt_percent is None else f"{report.gantt_percent} %"
    x = MARGIN
    for label, value in (
        ("Inicio del proyecto", date_label(report.project_start)),
        ("Fin del proyecto", date_label(report.project_end)),
        ("Avance", advance),
        ("Actividades", str(report.total_tasks)),
    ):
        _text(pdf, x, y, label, 8.5, FONT, SLATE)
        x += pdf.stringWidth(label, FONT, 8.5) + 7
        _text(pdf, x, y, value, 9, BOLD)
        x += pdf.stringWidth(value, BOLD, 9) + 26
    if period:
        label = period.label
        _text(pdf, RIGHT, y, label, 9, BOLD, TEAL, "right")
        _text(pdf, RIGHT - pdf.stringWidth(label, BOLD, 9) - 7, y,
              "Período representado", 8.5, FONT, SLATE, "right")
    if context:
        _text(pdf, MARGIN, table + 6, context, 8, FONT, TEAL)


def _column_position(column: int, x: float) -> tuple[float, str]:
    if column in (2, 3, 4):
        return x + COLUMNS[column] / 2, "center"
    return x + PADDING, "left"


def _grid(pdf: Canvas, top: float, bottom: float, period: Period | None):
    _fill(pdf, MARGIN, top, GRID - MARGIN, HEADER, INK)
    x = MARGIN
    for column, label in enumerate(LABELS):
        anchor, align = _column_position(column, x)
        _text(pdf, anchor, top + HEADER / 2 - 3, label, 8, BOLD, WHITE, align)
        _line(pdf, x, bottom, x, top, INNER if column else RULE)
        x += COLUMNS[column]
    _fill(pdf, GRID, top, RIGHT - GRID, HEADER, WASH)
    if period:
        band = HEADER / 2
        _fill(pdf, GRID, top, RIGHT - GRID, band, FAINT)
        for upper in (True, False):
            y = top + (band if upper else 0)
            font = BOLD if upper else FONT
            size = 9 if upper else 8
            for x, end, label in period.ticks(upper):
                if x > LEFT:
                    if upper:
                        _line(pdf, x, y, x, y + band, RULE, 0.65)
                        _line(pdf, x, bottom, x, top, RULE, 0.65)
                    else:
                        _line(pdf, x, bottom, x, y + band, INNER, 0.35)
                if upper and pdf.stringWidth(label, font, size) + 3 > end - x:
                    label = label.split()[0]
                if pdf.stringWidth(label, font, size) + 2 <= end - x:
                    _text(pdf, (x + end) / 2, y + band / 2 - size * 0.36, label,
                          size, font, INK if upper else SLATE, "center")
        _line(pdf, GRID, top + HEADER / 2, RIGHT, top + HEADER / 2)
    else:
        _text(pdf, GRID + 12, top + 15, "Sin fechas de actividad", 9, BOLD, SLATE)
    _line(pdf, GRID, top, RIGHT, top)
    _line(pdf, GRID, bottom, GRID, top + HEADER, SLATE, 0.7)
    _line(pdf, RIGHT, bottom, RIGHT, top + HEADER)


def _state(task):
    return STATES.get(task.category, STATES[None])


def _activity(pdf: Canvas, row: Row, left: float):
    font = BOLD if row.task.has_children else FONT
    lines = len(row.name) + len(row.state)
    y = row.center + ((lines - 1) * LINE + STATE_GAP) / 2 - 3
    for line in row.name:
        _text(pdf, left, y, line, NAME_SIZE, font)
        y -= LINE
    y -= STATE_GAP
    pdf.setFillColor(_state(row.task)[1])
    pdf.circle(left + 2.5, y + 3, 2.2, stroke=0, fill=1)
    for line in row.state:
        _text(pdf, left + STATE_OFFSET, y, line, color=SLATE)
        y -= LINE


def _cells(pdf: Canvas, row: Row):
    task = row.task
    days = task.duration_days
    duration = f"{days} d" if days else MISSING
    cells = (
        row.code, None, [duration], [date_label(task.start_date)],
        [date_label(task.due_date)], row.people, row.predecessors,
    )
    x = MARGIN
    for column, lines in enumerate(cells):
        anchor, align = _column_position(column, x)
        x += COLUMNS[column]
        if lines is None:
            _activity(pdf, row, anchor + row.indent)
            continue
        y = row.center + (len(lines) - 1) * LINE / 2 - 3
        font = BOLD if column == 0 and task.has_children else FONT
        for line in lines:
            color = SLATE if line == MISSING else TEAL if column == 0 else INK
            _text(pdf, anchor, y, line, font=font, color=color, align=align)
            y -= LINE
    bottom = row.center - row.height / 2
    _line(pdf, MARGIN, bottom, RIGHT, bottom, INNER)


def _summary_bar(pdf: Canvas, x: float, stop: float, y: float, color):
    cap = min(4, (stop - x) / 2)
    path = pdf.beginPath()
    path.moveTo(x, y + 4)
    for point in ((stop, y + 4), (stop, y - 5), (stop - cap, y),
                  (x + cap, y), (x, y - 5)):
        path.lineTo(*point)
    path.close()
    pdf.setFillColor(color)
    pdf.drawPath(path, stroke=0, fill=1)


def _bar(pdf: Canvas, period: Period, row: Row):
    task = row.task
    if not task.duration_days:
        return None
    start, end = task.start_date.toordinal(), task.due_date.toordinal()
    if end < period.start or start > period.end:
        return None
    x = period.x(max(period.start, start))
    stop = period.x(min(period.end, end) + 1)
    color = _state(task)[1]
    y = row.center
    if task.has_children:
        _summary_bar(pdf, x, stop, y, color)
    elif stop - x >= MIN_BAR:
        pdf.setFillColor(color)
        pdf.roundRect(x, y - BAR_HEIGHT / 2, stop - x, BAR_HEIGHT,
                      min(1.4, (stop - x) / 3), stroke=0, fill=1)
    if stop - x < MIN_BAR:
        middle = (x + stop) / 2
        _line(pdf, middle, y - BAR_HEIGHT / 2, middle, y + BAR_HEIGHT / 2, color, MIN_BAR)
    if start < period.start:
        _arrow(pdf, x - 6, y, -1, color, 5)
    if end > period.end:
        _arrow(pdf, stop + 6, y, 1, color, 5)
    return x, stop


def _connector(pdf, link: GanttDependency, rows, indices, bars, lanes, offsets):
    source, target = indices[link.predecessor_id], indices[link.successor_id]
    if abs(source - target) > 8:
        return False
    origin, destination = rows[source], rows[target]
    first, last = link.dependency_type
    x1 = bars[source][first == "F"]
    x2 = bars[target][last == "F"]
    y1 = origin.center + offsets[source, first]
    y2 = destination.center + offsets[target, last]
    outward = 1 if first == "F" else -1
    approach = 1 if last == "S" else -1
    exit_x = x1 + outward * ELBOW
    entry_x = x2 - approach * ELBOW
    low, high = sorted((source, target))
    obstacles = [bar for bar in bars[low + 1:high] if bar]
    occupied = [x for i in range(low, high) for x in lanes.get(i, ())]
    if first == last:
        preferred = max(exit_x, entry_x) if first == "F" else min(exit_x, entry_x)
    else:
        preferred = (exit_x + entry_x) / 2
    candidates = (preferred, preferred + 4 * outward, preferred - 4 * outward, exit_x, entry_x)
    clear = [x for x in candidates if GRID + 1 <= x <= RIGHT - 1
             and all(x <= a - ELBOW or x >= b + ELBOW for a, b in obstacles)]
    if not clear:
        return False
    offsets[source, first] += 4
    offsets[target, last] += 4
    lane = next((x for x in clear if all(abs(x - other) >= 3 for other in occupied)), clear[0])
    for i in range(low, high):
        lanes.setdefault(i, []).append(lane)

    sign = 1 if y2 > y1 else -1
    exit_y = origin.center + sign * (origin.height / 2 - 4)
    entry_y = destination.center - sign * (destination.height / 2 - 4)
    tip = x2 - approach * ARROW_GAP
    path = pdf.beginPath()
    path.moveTo(x1, y1)
    if (lane - x1) * outward >= ELBOW and (x2 - lane) * approach >= ELBOW:
        path.lineTo(lane, y1)
        path.lineTo(lane, y2)
    else:
        path.lineTo(exit_x, y1)
        path.lineTo(exit_x, exit_y)
        if high - low > 1:
            path.lineTo(lane, exit_y)
            path.lineTo(lane, entry_y)
        else:
            entry_y = exit_y
        path.lineTo(entry_x, entry_y)
        path.lineTo(entry_x, y2)
    path.lineTo(tip, y2)
    pdf.setStrokeColor(SLATE)
    pdf.setLineWidth(LINK_WIDTH)
    pdf.drawPath(path)
    _arrow(pdf, tip, y2, approach, SLATE, 3)
    return True


def _legend(pdf, rows, connected, continued, today, legacy, parent_bar):
    x = MARGIN
    y = rows[-1].center - rows[-1].height / 2 - 16

    def item(label: str, offset: float = 20):
        nonlocal x
        _text(pdf, x + offset, y - 3, label, LEGEND_SIZE, FONT, SLATE)
        x += offset + pdf.stringWidth(label, FONT, LEGEND_SIZE) + 18

    used = {_state(row.task)[0] for row in rows}
    for label, color in STATES.values():
        if label in used:
            _fill(pdf, x, y - 3, 14, 6, color)
            item(label)
    if parent_bar or connected or continued or today:
        _line(pdf, x - 2, y - 5, x - 2, y + 5)
        x += 16
    if parent_bar:
        _summary_bar(pdf, x, x + 14, y, INK)
        item("Con subtareas")
    if connected:
        _line(pdf, x, y, x + 15, y, SLATE, LINK_WIDTH)
        _arrow(pdf, x + 15, y, 1, SLATE)
        item("Dependencia", 21)
    if continued:
        _arrow(pdf, x + 5, y, 1, SLATE, 5)
        item("Continuación", 12)
    if today:
        _line(pdf, x, y - 5, x, y + 5, RED, 1)
        item("Hoy", 7)
    if legacy:
        item("s/t = sin tipo", 0)
    if any(cell[0].startswith("[") for row in rows for cell in (row.code, row.people, row.predecessors)):
        item("[n] Ver referencias al final", 0)
    if any(row.predecessors != [MISSING] for row in rows):
        help_text = "Predecesoras: EDT y tipo (S = inicio, F = fin)"
        if any(row.link_note is not None or any("p." in line for line in row.predecessors) for row in rows):
            help_text += " · p. = página de origen"
        if x + pdf.stringWidth(help_text, FONT, LEGEND_SIZE) > RIGHT:
            y -= 12
        _text(pdf, RIGHT, y - 3, help_text, LEGEND_SIZE, FONT, SLATE, "right")


def _footer(pdf, layout, page, section):
    y = MARGIN - 1
    _line(pdf, MARGIN, y + 12, RIGHT, y + 12)
    name = layout.title[0]
    if len(layout.title) > 1:
        name += "…"
    _text(pdf, MARGIN, y, name, 8.5, FONT, SLATE)
    if section:
        _text(pdf, RIGHT - 115, y, section, 8.5, FONT, SLATE, "right")
    _text(pdf, RIGHT, y, f"Página {page} de {layout.pages}", 8.5, BOLD, INK, "right")
    pdf.showPage()


def _schedule(pdf, layout: Layout, rows, period, page, today, legacy):
    top = layout.top
    bottom = rows[-1].center - rows[-1].height / 2 if rows else top
    for i, row in enumerate(rows):
        if row.task.has_children or i % 2:
            _fill(pdf, MARGIN, row.center - row.height / 2, RIGHT - MARGIN,
                  row.height, WASH if row.task.has_children else FAINT)
    _grid(pdf, top, bottom, period)
    if not rows:
        _text(pdf, MARGIN + 5, top - 25, "No hay actividades visibles en este proyecto.", 9, FONT, SLATE)
        _line(pdf, MARGIN, top - 44, RIGHT, top - 44)
        return
    current = period and period.start <= today.toordinal() <= period.end
    if current:
        x = period.x(today.toordinal() + 0.5)
        pdf.setDash(3, 2)
        _line(pdf, x, bottom, x, top, RED, 0.9)
        pdf.setDash()
        pdf.setFillColor(RED)
        pdf.circle(x, top, 2.2, stroke=0, fill=1)
    bars = []
    continued = False
    parent_bar = False
    for row in rows:
        _cells(pdf, row)
        bar = _bar(pdf, period, row) if period else None
        bars.append(bar)
        if bar:
            parent_bar |= row.task.has_children
            continued |= (
                row.task.start_date.toordinal() < period.start or row.task.due_date.toordinal() > period.end
            )
    indices = {row.task.id: i for i, row in enumerate(rows)}
    connected = False
    lanes = {}
    links = layout.connectors.get(page, ())
    counts = Counter()
    for link in links:
        counts[indices[link.predecessor_id], link.dependency_type[0]] += 1
        counts[indices[link.successor_id], link.dependency_type[1]] += 1
    offsets = {key: -2 * (count - 1) for key, count in counts.items()}
    for link in links:
        connected |= _connector(pdf, link, rows, indices, bars, lanes, offsets)
    _line(pdf, MARGIN, bottom, RIGHT, bottom, RULE, 0.7)
    _legend(pdf, rows, connected, continued, current, legacy, parent_bar)


def render_gantt_pdf(report: GanttExport, today: date) -> BytesIO:
    layout = plan_document(report)
    buffer = BytesIO()
    pdf = Canvas(buffer, pagesize=(WIDTH, HEIGHT), pageCompression=1)
    pdf.setTitle(f"Diagrama de Gantt - {report.project_name}")
    pdf.setAuthor("GM Ingenieros y Consultores")
    parents = {row.task.id: row for group in layout.sections for row in group if row.task.has_children}
    legacy = {d.successor_id for d in report.dependencies if not d.dependency_type}
    page = 0
    for i, rows in enumerate(layout.sections, 1):
        context = ""
        if rows and rows[0].task.parent_id:
            parent = parents[rows[0].task.parent_id]
            context = f"Continuación de {''.join(parent.code)}   /   {parent.task.name}"
            context = wrap(context, RIGHT - MARGIN)[0]
        has_legacy = any(row.task.id in legacy for row in rows)
        for j, period in enumerate(layout.periods, 1):
            page += 1
            _heading(pdf, report, layout, today, period, context)
            _schedule(pdf, layout, rows, period, page, today, has_legacy)
            parts = []
            if len(layout.sections) > 1:
                parts.append(f"Sección {i} de {len(layout.sections)}")
            if len(layout.periods) > 1:
                parts.append(f"Período {j} de {len(layout.periods)}")
            _footer(pdf, layout, page, "   /   ".join(parts))
    for i, lines in enumerate(layout.notes, 1):
        page += 1
        _heading(pdf, report, layout, today, None, "")
        _fill(pdf, MARGIN, layout.top, RIGHT - MARGIN, HEADER, INK)
        _text(pdf, MARGIN + 10, layout.top + 14, "Detalle de referencias", 10, BOLD, WHITE)
        for index, line in enumerate(lines):
            _text(pdf, MARGIN + 10, layout.top - 16 - index * 14, line, 9)
        _footer(pdf, layout, page, f"Referencias {i} de {len(layout.notes)}")
    pdf.save()
    buffer.seek(0)
    return buffer
