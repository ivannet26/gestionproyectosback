from datetime import date, timedelta

from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from ..models import Project, ProjectMember, ProyectoEstado, Task, TaskAssignee, TaskDependency, TaskOrder
from ..services.access import tasks_for_user
from ..services.charts import project_chart_data
from ..services.gantt_export import prepare_gantt_export
from ..services.presentation import task_snapshots
from ..services.scheduling import TYPES
from .test_project_statuses import ProjectApiFixture


class GanttExportTests(ProjectApiFixture):
    def setUp(self):
        super().setUp()
        self.day = date(2028, 2, 29)
        self.project = Project.objects.create(
            name="Proyecto de prueba", area=self.area, created_by=self.admin,
            start_date=self.day, end_date=self.day + timedelta(days=3),
        )
        ProjectMember.objects.create(project=self.project, worker=self.worker)
        self.closed = ProyectoEstado.objects.create(
            project=self.project, nombre="Entregado", categoria="CERRADO",
        )

    def task(self, name, **fields):
        return Task.objects.create(project=self.project, name=name, state_code="PENDIENTE", **fields)

    def export(self, user=None):
        return prepare_gantt_export(user or self.admin, self.project.pk)

    def assert_overview(self, report, user):
        summary = project_chart_data(user, self.project.pk)["summary"]
        self.assertEqual(report.total_tasks, summary["total_tasks"])
        self.assertEqual(report.closed_tasks, summary["completed_tasks"])
        self.assertEqual(report.completion_percent, summary["completion_percent"])

    def test_empty_project_has_no_synthetic_calendar_or_gantt_bar(self):
        report = self.export()
        self.assert_overview(report, self.admin)
        self.assertEqual(report.activities, ())
        self.assertEqual(report.dependencies, ())
        self.assertEqual(report.completion_percent, 0)
        self.assertIsNone(report.gantt_percent)
        self.assertIsNone(report.schedule_start)
        self.assertIsNone(report.schedule_end)

    def test_manual_sibling_order_depth_and_unpositioned_tasks(self):
        last = self.task("Sin posición")
        second = self.task("Segunda")
        first = self.task("Primera")
        child = self.task("Hija", parent=first)
        sibling = self.task("Otra hija", parent=first)
        leaf = self.task("Tercer nivel", parent=child)
        for task, position in [(leaf, 1), (second, 30), (first, 20), (child, 5), (sibling, 5)]:
            TaskOrder.objects.create(task=task, position=position)
        rows = self.export().activities
        self.assertEqual([row.id for row in rows], [first.pk, child.pk, leaf.pk, sibling.pk, second.pk, last.pk])
        self.assertEqual([row.wbs for row in rows], ["1", "1.1", "1.1.1", "1.2", "2", "3"])
        self.assertEqual([row.depth for row in rows], [0, 1, 2, 1, 0, 0])
        self.assertEqual([row.id for row in rows if row.has_children], [first.pk, child.pk])
        self.assertEqual(rows[2].parent_id, child.pk)

    def test_matches_gantt_presentation_when_a_parent_is_hidden(self):
        hidden = self.task("Privada", responsible=self.admin)
        visible = self.task("Visible", parent=hidden, responsible=self.worker)
        other = self.task("Otra", responsible=self.worker, estado=self.closed)
        TaskOrder.objects.create(task=other, position=10)
        TaskOrder.objects.create(task=visible, position=20)
        tasks = tasks_for_user(self.worker, self.project).select_related("responsible", "estado")
        snapshots = task_snapshots(tasks, self.project, self.worker)
        rows = self.export(self.worker).activities
        self.assertEqual([row.id for row in rows], [item["id"] for item in snapshots])
        self.assertEqual([row.category for row in rows], [item["state_category"] for item in snapshots])
        self.assertEqual([row.wbs for row in rows], ["1", "2"])
        self.assertIsNone(rows[1].parent_id)

    def test_calendar_inclusive_unbounded_and_incomplete(self):
        before = self.day - timedelta(days=2)
        after = self.day + timedelta(days=8)
        self.task("Un día", start_date=self.day, due_date=self.day)
        self.task("Fuera", start_date=before, due_date=after)
        self.task("Abierta", start_date=after)
        self.task("Sin fechas")
        self.task("Solo límite", due_date=self.day)
        report = self.export()
        self.assertEqual((report.project_start, report.project_end), (self.day, self.project.end_date))
        self.assertEqual((report.schedule_start, report.schedule_end), (before, after))
        self.assertEqual([row.duration_days for row in report.activities], [1, 11, None, None, None])
        self.assertIsNone(report.activities[2].due_date)
        self.assertIsNone(report.activities[4].start_date)

    def test_assignees_and_closure_follow_visible_tasks_not_progress(self):
        parent = self.task("Pendiente", responsible=self.worker, progress=100)
        child = self.task("Cerrada", parent=parent, estado=self.closed, progress=0)
        self.task("Sin asignar", progress=100)
        for person in (self.admin, self.worker):
            TaskAssignee.objects.create(task=child, worker=person)
        TaskAssignee.objects.create(task=parent, worker=self.worker)
        report = self.export()
        self.assert_overview(report, self.admin)
        self.assertEqual([r.assignees for r in report.activities], [
            ("Nombre worker",), ("Nombre admin", "Nombre worker"), (),
        ])
        self.assertEqual(report.activities[1].state_name, "Entregado")
        self.assertEqual(report.subtasks, 1)
        self.assertEqual((report.completion_percent, report.gantt_percent), (33.33, 33))
        mine = self.export(self.worker)
        self.assert_overview(mine, self.worker)
        self.assertEqual(mine.gantt_percent, 50)
        Task.objects.filter(pk=parent.pk).update(estado=self.closed)
        self.assertEqual(self.export().gantt_percent, 67)

    def test_typed_and_legacy_dependencies_use_visible_wbs(self):
        first = self.task("Origen")
        for kind in (*TYPES, None):
            target = self.task(str(kind), parent=first)
            TaskDependency.objects.create(
                project=self.project, predecessor=first, successor=target, dependency_type=kind,
            )
        report = self.export()
        self.assertEqual([link.dependency_type for link in report.dependencies], [*TYPES, None])
        for link, row in zip(report.dependencies, report.activities[1:], strict=True):
            self.assertEqual((link.predecessor_id, link.predecessor_wbs), (first.pk, "1"))
            self.assertEqual((link.successor_id, link.successor_wbs), (row.id, row.wbs))

    def test_rounds_half_up_for_display_and_ignores_foreign_status(self):
        other = Project.objects.create(name="Otro", area=self.area, created_by=self.admin)
        foreign = ProyectoEstado.objects.create(project=other, nombre="Reservado", categoria="CERRADO")
        self.task("Terminada", estado=self.closed)
        self.task("Sin estado válido", estado=foreign)
        for index in range(6):
            self.task(str(index))
        report = self.export()
        self.assert_overview(report, self.admin)
        self.assertEqual((report.completion_percent, report.gantt_percent), (12.5, 13))
        self.assertNotIn("Reservado", repr(report))

    def test_hidden_parent_and_links_do_not_disclose_restricted_data(self):
        hidden = self.task("Privada", responsible=self.admin, estado=self.closed)
        archived = self.task("Archivada", responsible=self.worker, archived=True)
        child = self.task("Visible", parent=hidden, responsible=self.worker)
        other = self.task("También visible", responsible=self.worker)
        for source, target in [(hidden, child), (other, hidden), (archived, child), (child, other)]:
            TaskDependency.objects.create(project=self.project, predecessor=source, successor=target)
        report = self.export(self.worker)
        self.assertEqual([row.id for row in report.activities], [child.pk, other.pk])
        self.assertEqual(report.closed_tasks, 0)
        self.assertIsNone(report.activities[0].parent_id)
        self.assertEqual(report.activities[0].wbs, "1")
        self.assertEqual(report.subtasks, 0)
        self.assertNotIn("Nombre admin", repr(report))
        self.assertEqual([(d.predecessor_wbs, d.successor_wbs) for d in report.dependencies], [("1", "2")])
        self.assertEqual(self.export().total_tasks, 3)

    def test_project_permissions(self):
        with self.assertRaises(PermissionDenied):
            self.export(AnonymousUser())
        with self.assertRaises(NotFound):
            self.export(self._account("external", "TRABAJADOR"))
        self.project.archived = True
        self.project.save(update_fields=["archived"])
        with self.assertRaises(NotFound):
            self.export()

    def test_cycle_is_rejected_instead_of_silently_losing_rows(self):
        first = self.task("Uno")
        child = self.task("Dos", parent=first)
        Task.objects.filter(pk=first.pk).update(parent=child)
        with self.assertRaises(ValidationError):
            self.export()

    def test_deep_hierarchy_is_iterative(self):
        Task.objects.bulk_create([
            Task(id=10000 + i, project=self.project, parent_id=9999 + i if i else None,
                 state_code="PENDIENTE", name=str(i))
            for i in range(1100)
        ])
        report = self.export()
        self.assertEqual(report.activities[-1].depth, 1099)
        self.assertEqual(report.activities[-1].wbs, "1" + ".1" * 1099)

    def test_bounded_read_only_queries(self):
        previous = 0
        for size in (5, 100, 1000):
            Task.objects.bulk_create([
                Task(project=self.project, name=str(i), state_code="PENDIENTE", responsible=self.worker)
                for i in range(previous, size)
            ])
            previous = size
            with CaptureQueriesContext(connection) as queries:
                report = self.export(self.worker)
            self.assertEqual(report.total_tasks, size)
            statements = [q["sql"].split()[0].upper() for q in queries]
            self.assertEqual(statements.count("SELECT"), 4)
            self.assertFalse(set(statements) & {"INSERT", "UPDATE", "DELETE", "REPLACE"})
