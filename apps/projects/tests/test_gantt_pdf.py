from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from itertools import pairwise
from unittest import TestCase
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext
from reportlab.pdfbase.pdfmetrics import stringWidth

from ..models import Project, ProjectMember, Task, TaskDependency
from ..services.gantt_export import GanttActivity, GanttDependency, GanttExport
from ..services.gantt_layout import (
    BOLD,
    BOTTOM,
    COLUMNS,
    FONT,
    LEFT,
    LINE,
    MISSING,
    NAME_SIZE,
    PADDING,
    SPAN,
    Period,
    date_label,
    plan_document,
)
from ..services.gantt_pdf import ARROW_GAP, LABELS, _bar, render_gantt_pdf
from ..services.scheduling import TYPES
from .test_project_statuses import ProjectApiFixture

DAY = date(2028, 2, 29)


def activity(number, **fields):
    base = GanttActivity(
        number, str(number), f"Inspección {number}", 0, None, False,
        "En ejecución", "ACTIVO", (), DAY, DAY,
    )
    return replace(base, **fields)


def schedule(rows, links=()):
    days = [d for row in rows for d in (row.start_date, row.due_date) if d]
    return GanttExport(
        1, "Ingeniería en Ñaña", None, None, min(days, default=None), max(days, default=None),
        tuple(rows), tuple(links), 0, sum(row.parent_id is not None for row in rows),
    )


class GanttLayoutTests(TestCase):
    def test_headers_dates_and_duration_fit_with_padding(self):
        for label, width in zip(LABELS, COLUMNS, strict=True):
            self.assertLessEqual(stringWidth(label, BOLD, 8), width - 2 * PADDING)
        for width in COLUMNS[3:5]:
            self.assertLessEqual(stringWidth(date_label(DAY), FONT, 8), width - 2 * PADDING)
        self.assertLessEqual(stringWidth(f"{date.max.toordinal()} d", FONT, 8), COLUMNS[2] - 2 * PADDING)

    def test_assignees_start_on_separate_lines_and_missing_values_are_consistent(self):
        people = ("Ana Isabel Sierra Prado", "José Pérez")
        report = schedule([activity(1, assignees=people), activity(2)])
        first, second = plan_document(report).sections[0]
        self.assertEqual(" ".join(line.strip() for line in first.people), "; ".join(people))
        self.assertEqual(first.people[-1], people[-1])
        self.assertGreater(first.height, second.height)
        for line in first.people:
            self.assertLessEqual(stringWidth(line, FONT, 8), COLUMNS[5] - 2 * PADDING)
        self.assertEqual(second.people, [MISSING])
        self.assertEqual(second.predecessors, [MISSING])
        self.assertEqual(date_label(None), MISSING)

    def test_single_page_omits_redundant_origin_and_section(self):
        report = schedule([activity(1), activity(2)], [GanttDependency(1, 2, "1", "2", "FS")])
        self.assertEqual(plan_document(report).sections[0][1].predecessors, ["1 FS"])
        with patch("apps.projects.services.gantt_pdf._footer") as footer:
            render_gantt_pdf(report, DAY)
        self.assertEqual(footer.call_args.args[2:], (1, ""))

    def test_scale_and_inclusive_positions(self):
        first = DAY.toordinal()
        for days, scale in ((1, "day"), (31, "day"), (70, "week"), (366, "month"), (1096, "quarter")):
            period = Period(first, first + days - 1)
            self.assertEqual(period.scale, scale)
            for upper in (False, True):
                ticks = list(period.ticks(upper))
                self.assertEqual(ticks[0][0], LEFT)
                self.assertAlmostEqual(ticks[-1][1], LEFT + SPAN)
                for a, b in pairwise(ticks):
                    self.assertEqual(a[1], b[0])
            self.assertAlmostEqual(period.x(first + 1) - LEFT, SPAN / days)

    def test_no_fictitious_dates_or_bars(self):
        for rows in ([], [activity(1, start_date=None, due_date=None)]):
            report = schedule(rows)
            layout = plan_document(report)
            self.assertEqual(layout.periods, [None])
            self.assertEqual(layout.pages, 1)
            self.assertEqual(len(layout.sections[0]), len(rows))
            with patch("apps.projects.services.gantt_pdf._bar") as bar:
                self.assertTrue(render_gantt_pdf(report, DAY).read().startswith(b"%PDF-"))
                bar.assert_not_called()
        partial = schedule([activity(1, due_date=None), activity(2)], [GanttDependency(1, 2, "1", "2", "FS")])
        self.assertFalse(plan_document(partial).connectors)

    def test_long_names_deep_hierarchy_and_appendix_are_lossless(self):
        rows = [
            activity(
                i, name="Ñáéíóú" * 30, wbs="1" + ".1" * (i - 1), has_children=i < 48,
                parent_id=i - 1 if i > 1 else None, depth=i - 1,
            )
            for i in range(1, 49)
        ]
        rows[-1] = replace(rows[-1], assignees=tuple(f"Persona{n}" for n in range(2000)))
        links = [GanttDependency(r.id, 48, r.wbs, rows[-1].wbs, "FF") for r in rows[:-1]]
        report = replace(schedule(rows, links), project_name="Ingeniería y ejecución " * 7)
        layout = plan_document(report)
        self.assertGreater(len(layout.title), 1)
        self.assertGreater(len(layout.notes), 1)
        notes = " ".join(line for page in layout.notes for line in page)
        self.assertIn("Persona1999", notes)
        self.assertEqual(notes.count("FF"), len(links))
        self.assertEqual([row.task for section in layout.sections for row in section], rows)
        for section in layout.sections:
            cursor = layout.top
            for row in section:
                self.assertEqual(row.center, cursor - row.height / 2)
                cursor -= row.height
                self.assertGreaterEqual(cursor, BOTTOM)
                self.assertEqual("".join(row.name), row.task.name)
                self.assertGreaterEqual(row.height, (len(row.name) + len(row.state)) * LINE)
                if row.task.has_children:
                    for line in row.name:
                        self.assertLessEqual(
                            stringWidth(line, BOLD, NAME_SIZE), COLUMNS[1] - row.indent - 2 * PADDING,
                        )

    def test_keep_parent_with_first_child_and_reference_other_section(self):
        capacity = len(plan_document(schedule([activity(i) for i in range(1, 60)])).sections[0])
        rows = [activity(i) for i in range(1, capacity)]
        rows.extend([
            activity(capacity, has_children=True),
            activity(capacity + 1, depth=1, parent_id=capacity, wbs=f"{capacity}.1"),
        ])
        layout = plan_document(schedule(rows, [GanttDependency(1, capacity, "1", str(capacity), "SS")]))
        self.assertEqual(len(layout.sections), 2)
        self.assertEqual([row.task for row in layout.sections[1]], rows[-2:])
        self.assertEqual(layout.sections[1][0].predecessors, ["1 SS p.1"])
        self.assertFalse(layout.connectors)

    def test_cross_period_dependencies_use_only_real_endpoints(self):
        end = DAY + timedelta(days=3700)
        rows = [activity(1, due_date=end), activity(2, due_date=end)]
        for kind, page in (("FS", None), ("SF", None), ("SS", 1), ("FF", 3), (None, None)):
            link = GanttDependency(1, 2, "1", "2", kind)
            report = schedule(rows, [link])
            layout = plan_document(report)
            self.assertEqual(layout.pages, 3)
            self.assertEqual(layout.periods[0].start, DAY.toordinal())
            self.assertEqual(layout.periods[-1].end, end.toordinal())
            for left, right in zip(layout.periods, layout.periods[1:]):
                self.assertEqual(left.end + 1, right.start)
            self.assertEqual(dict(layout.connectors), {page: [link]} if page else {})
            origin = 3 if kind in ("FS", "FF") else 1
            self.assertEqual(layout.sections[0][1].predecessors, [f"1 {kind or 's/t'} p.{origin}"])
            self.assertTrue(render_gantt_pdf(report, DAY).read().rstrip().endswith(b"%%EOF"))

    def test_vector_connectors_follow_each_start_and_finish(self):
        rows = [activity(1, due_date=DAY + timedelta(days=2)),
                activity(2, start_date=DAY + timedelta(days=4), due_date=DAY + timedelta(days=5))]
        for kind in TYPES:
            report = schedule(rows, [GanttDependency(1, 2, "1", "2", kind)])
            with patch("apps.projects.services.gantt_pdf._arrow") as arrow:
                render_gantt_pdf(report, DAY)
            arrows = [call.args for call in arrow.call_args_list if call.args[1] >= LEFT]
            self.assertEqual(len(arrows), 1)
            args = arrows[0]
            self.assertAlmostEqual(args[1] + args[3] * ARROW_GAP, LEFT + SPAN * (4 / 6 if kind[1] == "S" else 1))
            self.assertEqual(args[3], 1 if kind[1] == "S" else -1)

    def test_shared_finish_arrows_have_distinct_positions(self):
        rows = [activity(i) for i in range(1, 4)]
        links = [GanttDependency(i, 3, str(i), "3", "FF") for i in (1, 2)]
        report = schedule(rows, links)
        with patch("apps.projects.services.gantt_pdf._arrow") as arrow:
            render_gantt_pdf(report, DAY)
        tips = [c.args for c in arrow.call_args_list if c.args[1] >= LEFT]
        self.assertEqual(len(tips), 2)
        self.assertNotEqual(tips[0][2], tips[1][2])
        for tip in tips:
            self.assertAlmostEqual(tip[1], LEFT + SPAN + ARROW_GAP)

    def test_minimum_mark_preserves_exact_endpoints_and_skips_incomplete_dates(self):
        start = DAY.toordinal()
        period = Period(start, start + 1460)
        rows = plan_document(schedule([activity(1), activity(2, due_date=None)])).sections[0]
        with patch("apps.projects.services.gantt_pdf._line") as mark:
            self.assertEqual(_bar(None, period, rows[0]), (LEFT, period.x(start + 1)))
            self.assertIsNone(_bar(None, period, rows[1]))
        mark.assert_called_once()
        self.assertAlmostEqual(mark.call_args.args[1], period.x(start + 0.5))

    def test_parallel_downloads_have_independent_buffers(self):
        def generate(number):
            report = replace(schedule([activity(number)]), project_name=f"Proyecto{number}")
            return render_gantt_pdf(report, DAY).read()

        with ThreadPoolExecutor(max_workers=4) as pool:
            for number, content in enumerate(pool.map(generate, range(8))):
                self.assertIn(f"Proyecto{number}".encode(), content)
                self.assertTrue(content.rstrip().endswith(b"%%EOF"))


class GanttDownloadTests(ProjectApiFixture):
    def setUp(self):
        super().setUp()
        self.project = Project.objects.create(
            name='Obra / Ñaña: "Diseño" & cálculo', area=self.area, created_by=self.admin,
        )
        ProjectMember.objects.create(project=self.project, worker=self.worker)
        self.path = f"{self.project.pk}/gantt/export/pdf/"

    def test_access_and_json_errors_including_pdf_accept(self):
        response = self.client.get(f"/api/projects/{self.path}", HTTP_ACCEPT="application/pdf")
        self.assertEqual(response.status_code, 401)
        self.assertIn("code", response.json())
        external = self._account("external", "TRABAJADOR")
        response = self._request("get", self.path, user=external)
        self.assertEqual(response.status_code, 404)
        self.assertIn("code", response.json())

    def test_empty_download_is_a_private_pdf_with_safe_filename(self):
        self.client.defaults["HTTP_ACCEPT"] = "application/pdf"
        response = self._request("get", self.path, user=self.admin)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Access-Control-Expose-Headers"], "Content-Disposition")
        self.assertEqual(response["Content-Disposition"],
                         f'attachment; filename="Gantt_obra_nana_diseno_calculo_{self.today}.pdf"')
        pdf = b"".join(response.streaming_content)
        self.assertEqual(int(response["Content-Length"]), len(pdf))
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"/FontFile2", pdf)
        self.assertNotIn(b"/Subtype /Image", pdf)

    def test_invalid_hierarchy_preserves_validation_error_before_rendering(self):
        task = Task.objects.create(project=self.project, name="Ciclo")
        Task.objects.filter(pk=task.pk).update(parent=task)
        self.client.defaults["HTTP_ACCEPT"] = "application/pdf"
        with patch("apps.projects.views.render_gantt_pdf") as render:
            response = self._request("get", self.path, user=self.admin)
        render.assert_not_called()
        self.assertEqual(response.status_code, 400)
        self.assertIn("code", response.json())

    def test_only_permitted_activities_reach_pdf_and_drawing_executes_no_sql(self):
        hidden = Task.objects.create(project=self.project, name="Privada", responsible=self.admin)
        visible = Task.objects.create(
            project=self.project, name="Pública", parent=hidden, responsible=self.worker,
        )
        Task.objects.create(project=self.project, name="Archivada", archived=True, responsible=self.worker)
        TaskDependency.objects.create(
            project=self.project, predecessor=hidden, successor=visible, dependency_type="FS",
        )
        with patch("apps.projects.views.render_gantt_pdf", wraps=render_gantt_pdf) as render:
            response = self._request("get", self.path, user=self.worker)
            self.assertEqual(response.status_code, 200)
            response.close()
        report, today = render.call_args.args
        self.assertEqual([r.name for r in report.activities], ["Pública"])
        self.assertEqual(report.dependencies, ())
        self.assertIsNone(report.activities[0].parent_id)
        with CaptureQueriesContext(connection) as queries:
            render_gantt_pdf(report, today)
        self.assertEqual(len(queries), 0)
