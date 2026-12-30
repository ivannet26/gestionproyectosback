from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from math import ceil
from pathlib import Path
from unicodedata import normalize

import reportlab
from reportlab.lib.pagesizes import A3, landscape
from reportlab.pdfbase.pdfmetrics import registerFont, stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from rest_framework.exceptions import ValidationError

from .gantt_export import GanttActivity, GanttDependency, GanttExport

WIDTH, HEIGHT = landscape(A3)
MARGIN = 26
RIGHT = WIDTH - MARGIN
COLUMNS = (40, 184, 56, 60, 60, 98, 74)
PADDING = 6
GRID = MARGIN + sum(COLUMNS)
LEFT = GRID + 9
SPAN = RIGHT - 9 - LEFT
BOTTOM = 70
HEADER = 36
LINE = 10.5
STATE_GAP = 2
STATE_OFFSET = 9
NAME_SIZE = 9
TITLE_SIZE = 16
TITLE_LINE = 19
MISSING = "—"
FONT = "Vera"
BOLD = "VeraBold"
FONTS = Path(reportlab.__file__).parent / "fonts"
registerFont(TTFont(FONT, str(FONTS / "Vera.ttf")))
registerFont(TTFont(BOLD, str(FONTS / "VeraBd.ttf")))
MONTHS = ("Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic")
MAX_PAGES = 1000


def wrap(text: str, width: float, font: str = FONT, size: float = 8, limit: int | None = None) -> list[str]:
    lines = []
    line = ""
    for word in normalize("NFC", text).split():
        candidate = f"{line} {word}" if line else word
        if stringWidth(candidate, font, size) <= width:
            line = candidate
            continue
        if line:
            lines.append(line)
            if limit and len(lines) >= limit:
                return lines
            if stringWidth(word, font, size) <= width:
                line = word
                continue
        line = ""
        used = 0
        for char in word:
            advance = stringWidth(char, font, size)
            if used + advance > width:
                lines.append(line)
                if limit and len(lines) >= limit:
                    return lines
                line = ""
                used = 0
            used += advance
            line += char
    if line:
        lines.append(line)
    return lines


def date_label(value: date | None) -> str:
    return value.strftime("%d/%m/%Y") if value else MISSING


@dataclass(frozen=True, slots=True)
class Period:
    start: int
    end: int

    def x(self, ordinal: float) -> float:
        return LEFT + SPAN * (ordinal - self.start) / (self.end - self.start + 1)

    @property
    def label(self) -> str:
        return " – ".join(date_label(date.fromordinal(day)) for day in (self.start, self.end))

    @property
    def scale(self) -> str:
        days = self.end - self.start + 1
        if days <= 31:
            return "day"
        if days <= 140:
            return "week"
        if days <= 650:
            return "month"
        return "quarter"

    def ticks(self, upper: bool):
        unit = self.scale
        if upper:
            unit = "month" if unit in ("day", "week") else "year"
        cursor = self.start
        while cursor <= self.end:
            day = date.fromordinal(cursor)
            if unit == "day":
                label = str(day.day)
                stop = cursor + 1
            elif unit == "week":
                label = f"S{day.isocalendar().week:02}"
                stop = cursor + 7 - day.weekday()
            else:
                step = {"month": 1, "quarter": 3, "year": 12}[unit]
                month = day.year * 12 + day.month - 1
                year, offset = divmod((month // step + 1) * step, 12)
                stop = date(year, offset + 1, 1).toordinal() if year <= 9999 else self.end + 1
                if unit == "year":
                    label = str(day.year)
                elif unit == "quarter":
                    label = f"T{(day.month - 1) // 3 + 1}"
                else:
                    label = MONTHS[day.month - 1] + (f" {day.year}" if upper else "")
            stop = min(stop, self.end + 1)
            yield self.x(cursor), self.x(stop), label
            cursor = stop


def periods(report: GanttExport) -> list[Period | None]:
    if not report.schedule_start or not report.schedule_end:
        return [None]
    first = report.schedule_start.toordinal()
    days = report.schedule_end.toordinal() - first + 1
    count = ceil(days / 1461)
    return [
        Period(first + days * i // count, first + days * (i + 1) // count - 1)
        for i in range(count)
    ]


@dataclass(slots=True)
class Row:
    task: GanttActivity
    code: list[str]
    name: list[str]
    state: list[str]
    people: list[str]
    predecessors: list[str]
    indent: float
    height: float
    link_note: int | None = None
    center: float = 0


@dataclass(slots=True)
class Layout:
    title: list[str]
    top: float
    periods: list[Period | None]
    sections: list[list[Row]]
    connectors: dict[int, list[GanttDependency]]
    notes: list[list[str]]

    @property
    def pages(self) -> int:
        return len(self.sections) * len(self.periods) + len(self.notes)


def _row(task: GanttActivity, predecessors: str, notes: list[tuple[str, str]]) -> Row:
    def cell(values: tuple[str, ...], column: int, label: str, font: str = FONT) -> list[str]:
        lines = []
        width = COLUMNS[column] - 2 * PADDING
        continuation = "  " if len(values) > 1 else ""
        if continuation:
            width -= stringWidth(continuation, font, 8)
        for i, value in enumerate(values):
            if i < len(values) - 1:
                value += ";"
            parts = wrap(value, width, font, limit=6 - len(lines))
            if parts:
                lines.append(parts[0])
                lines.extend(continuation + part for part in parts[1:])
            if len(lines) > 5:
                notes.append((label, "; ".join(values)))
                return [f"[{len(notes)}]"]
        return lines or [MISSING]

    indent = min(task.depth * 9, 45)
    font = BOLD if task.has_children else FONT
    width = COLUMNS[1] - 2 * PADDING - indent
    name = wrap(task.name, width, font, NAME_SIZE)
    state = wrap(task.state_name, width - STATE_OFFSET)
    code = cell((task.wbs,), 0, "EDT", font)
    people = cell(task.assignees, 5, "Responsables")
    index = len(notes)
    links = cell((predecessors,), 6, "Predecesoras")
    activity_height = (len(name) + len(state)) * LINE + STATE_GAP
    height = max(activity_height, max(len(code), len(people), len(links)) * LINE) + 8
    return Row(task, code, name, state, people, links, indent, height,
               link_note=index if len(notes) > index else None)


def _sections(rows: list[Row], top: float) -> list[list[Row]]:
    sections = [[]]
    cursor = top
    for index, row in enumerate(rows):
        needed = row.height
        if row.task.has_children:
            needed += rows[index + 1].height
        if sections[-1] and cursor - needed < BOTTOM:
            sections.append([])
            cursor = top
        row.center = cursor - row.height / 2
        sections[-1].append(row)
        cursor -= row.height
    return sections


def _references(
    links: list[GanttDependency], pages: dict[int, int] | None = None, local_page: int | None = None,
) -> str:
    entries = []
    for link in links:
        page = pages[link.predecessor_id] if pages else MAX_PAGES
        kind = link.dependency_type or "s/t"
        suffix = "" if page == local_page else f" p.{page}"
        entries.append(f"{link.predecessor_wbs} {kind}{suffix}")
    return "; ".join(entries)


def _appendix(notes: list[tuple[str, str]], top: float) -> list[list[str]]:
    capacity = int((top - BOTTOM - 12) / 14)
    pages = []
    for number, (label, value) in enumerate(notes, 1):
        prefix = f"[{number}] {label}"
        lines = wrap(f"{prefix} / {value}", RIGHT - MARGIN - 20, FONT, 9)
        if not pages or len(pages[-1]) + min(len(lines), capacity) > capacity:
            pages.append([])
        for line in lines:
            if len(pages[-1]) == capacity:
                pages.append([f"{prefix} (continuación)"])
            pages[-1].append(line)
    return pages


def plan_document(report: GanttExport) -> Layout:
    title = wrap(report.project_name, RIGHT - MARGIN - 260, BOLD, TITLE_SIZE)
    top = HEIGHT - MARGIN - 52 - len(title) * TITLE_LINE - HEADER
    windows = periods(report)
    incoming = defaultdict(list)
    degree = Counter()
    for link in report.dependencies:
        incoming[link.successor_id].append(link)
        degree.update((link.predecessor_id, link.successor_id))

    notes = []
    rows = [_row(t, _references(incoming[t.id]), notes) for t in report.activities]
    sections = _sections(rows, top)
    page_base = {
        row.task.id: 1 + i * len(windows)
        for i, group in enumerate(sections) for row in group
    }
    ends = [period.end for period in windows if period]
    tasks = {row.task.id: row.task for row in rows}

    def page_for(task_id: int, side: str) -> int:
        task = tasks[task_id]
        if not task.duration_days:
            return page_base[task_id]
        day = task.start_date if side == "S" else task.due_date
        return page_base[task_id] + bisect_left(ends, day.toordinal())

    connectors = defaultdict(list)
    for row in rows:
        task_id = row.task.id
        links = incoming[task_id]
        if not links:
            continue
        pages = {}
        for link in links:
            source = link.predecessor_id
            kind = link.dependency_type
            page = page_for(source, kind[0]) if kind else page_base[source]
            pages[source] = page
            if (kind and tasks[source].duration_days and row.task.duration_days
                    and max(degree[source], degree[task_id]) <= 3
                    and page == page_for(task_id, kind[1])):
                connectors[page].append(link)
        if row.link_note is not None:
            notes[row.link_note] = ("Predecesoras", _references(links, pages))
        else:
            local_page = page_base[task_id] if len(windows) == 1 else None
            row.predecessors = wrap(_references(links, pages, local_page), COLUMNS[6] - 2 * PADDING)

    layout = Layout(title, top, windows, sections, connectors, _appendix(notes, top))
    if layout.pages > MAX_PAGES:
        raise ValidationError(
            f"El cronograma supera las {MAX_PAGES} páginas. Revisa las fechas y la extensión del proyecto."
        )
    return layout
