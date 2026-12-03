from datetime import time, timedelta
from uuid import uuid4
import unittest

from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from ..models import QuickTaskOperation, RelationOption, TaskFavorite, TaskDependency, TaskRelation
from ..services.quick_tasks import favorites, operate, set_task_favorite, task_revision, undo
from ..services.task_detail import manage_relation
from ..services.tasks import manage_dependency
from . import test_performance as fixtures


class QuickActionsTests(unittest.TestCase):
    tables = fixtures.PerformanceRegressionTests.tables + [QuickTaskOperation, RelationOption, TaskFavorite]
    setUpClass = classmethod(fixtures.PerformanceRegressionTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.PerformanceRegressionTests.tearDownClass.__func__)
    setUp = fixtures.PerformanceRegressionTests.setUp
    tearDown = fixtures.PerformanceRegressionTests.tearDown
    project = fixtures.PerformanceRegressionTests.project
    task = fixtures.PerformanceRegressionTests.task

    def test_undo_expiry_replay_and_newer_edit(self):
        p = self.project()
        t = self.task(p, 1)
        admin = self.fixture.admin
        old = task_revision(t)
        key = uuid4()
        op = operate(admin, p.pk, t.pk, key, "unschedule", old)
        self.assertEqual(operate(admin, p.pk, t.pk, key, "unschedule", old).pk, op.pk)
        t.refresh_from_db()
        self.assertIsNone(t.start_date)
        undo(admin, p.pk, t.pk, key)
        undo(admin, p.pk, t.pk, key)
        t.refresh_from_db()
        self.assertEqual(t.start_date, self.fixture.today)
        op = operate(admin, p.pk, t.pk, uuid4(), "unschedule", task_revision(t))
        type(t).objects.filter(pk=t.pk).update(updated_at=timezone.now() + timedelta(seconds=1))
        with self.assertRaises(ValidationError):
            undo(admin, p.pk, t.pk, op.pk)
        op.expires = timezone.now() - timedelta(seconds=1)
        op.save()
        with self.assertRaises(ValidationError):
            undo(admin, p.pk, t.pk, op.pk)

    def test_remove_restore_references_and_permission(self):
        p = self.project()
        a, b = self.task(p, 1), self.task(p, 2)
        user = self.fixture.admin
        for _ in range(2):
            set_task_favorite(user, p.pk, a.pk, True)
        self.assertEqual(len(favorites(user)), 1)
        self.assertFalse(favorites(self.fixture.worker))
        manage_dependency(user, p.pk, b.pk, a.pk, dependency_type="FS")
        with self.assertRaises(ValidationError):
            manage_dependency(user, p.pk, a.pk, b.pk, dependency_type="FS")
        for other in (b, self.task(p, 3)):
            manage_relation(
                user, p.pk, a.pk, {"target_id": other.pk, "name": "  Revisión   BIM " if other == b else "REVISIÓN BIM"}
            )
        self.assertEqual(RelationOption.objects.count(), 1)
        with self.assertRaises(ValidationError):
            manage_relation(user, p.pk, a.pk, {"target_id": b.pk, "name": "revisión BIM"})
        outsider = self.task(self.project(2), 4)
        with self.assertRaises(NotFound):
            manage_relation(user, p.pk, a.pk, {"target_id": outsider.pk, "name": "Revisión"})
        a.refresh_from_db()
        with self.assertRaises(PermissionDenied):
            operate(self.fixture.worker, p.pk, a.pk, uuid4(), "delete", task_revision(a))
        op = operate(user, p.pk, a.pk, uuid4(), "delete", task_revision(a))
        self.assertFalse(favorites(user))
        self.assertFalse(TaskDependency.objects.exists())
        undo(user, p.pk, a.pk, op.pk)
        self.assertEqual(len(favorites(user)), 1)
        self.assertEqual(TaskDependency.objects.get().dependency_type, "FS")

    def test_hour_precision_and_actor_checked_on_undo(self):
        project = self.project()
        task = self.task(project, 1, start_time=time(9), due_time=time(17, 30), calendar_precision="hour")
        admin = self.fixture.admin
        op = operate(admin, project.pk, task.pk, uuid4(), "unschedule", task_revision(task))
        task.refresh_from_db()
        self.assertEqual((task.start_time, task.due_time, task.start_date, task.due_date), (None,) * 4)
        with self.assertRaises(NotFound):
            undo(self.fixture.worker, project.pk, task.pk, op.pk)
        undo(admin, project.pk, task.pk, op.pk)
        task.refresh_from_db()
        self.assertEqual((task.calendar_precision, task.start_time, task.due_time), ("hour", time(9), time(17, 30)))

    def test_restore_is_atomic_when_a_linked_task_has_been_removed(self):
        project = self.project()
        tasks = [self.task(project, i) for i in range(3)]
        source, first, second = tasks
        user = self.fixture.admin
        for target in (first, second):
            manage_relation(user, project.pk, source.pk, {"target_id": target.pk, "name": "Consulta"})
        source.refresh_from_db()
        op = operate(user, project.pk, source.pk, uuid4(), "delete", task_revision(source))
        second.refresh_from_db()
        operate(user, project.pk, second.pk, uuid4(), "delete", task_revision(second))
        with self.assertRaises(ValidationError):
            undo(user, project.pk, source.pk, op.pk)
        source.refresh_from_db()
        self.assertTrue(source.archived)
        self.assertFalse(TaskRelation.objects.filter(project=project).exists())
