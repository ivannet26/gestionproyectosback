from datetime import timedelta
import unittest
from uuid import uuid4
from unittest.mock import patch

from django.db import connection
from django.db import transaction
from django.utils import timezone

from apps.projects.models import Task, TaskActivity, TaskDependency
from apps.projects.services.audit import audit_actor
from apps.projects.services.calendar import calendar_revision
from apps.projects.services.scheduling import schedule_value
from . import test_projects as fixtures


class SchedulingContractTests(unittest.TestCase):
    account = fixtures.ProjectFlowTests.account
    request = fixtures.ProjectFlowTests.request
    project_payload = fixtures.ProjectFlowTests.project_payload
    project = fixtures.ProjectFlowTests.project
    assigned_project = fixtures.ProjectFlowTests.assigned_project

    def task_payload(self, **changes):
        data = fixtures.ProjectFlowTests.task_payload(self, **changes)
        if "schedule" in changes:
            data.pop("due_date", None)
        return data

    task = fixtures.ProjectFlowTests.task
    setUpClass = classmethod(fixtures.ProjectFlowTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.ProjectFlowTests.tearDownClass.__func__)
    setUp = fixtures.ProjectFlowTests.setUp
    tearDown = fixtures.ProjectFlowTests.tearDown

    def day(self, start, end=None):
        return {
            "precision": "day",
            "start": str(self.today + timedelta(days=start)),
            "end": str(self.today + timedelta(days=end)) if end is not None else None,
            "timezone": "America/Lima",
        }

    def patch_task(self, task, **changes):
        task.refresh_from_db()
        payload = {"expected_calendar_revision": str(calendar_revision(task)), "calendar_intent_id": str(uuid4()), **changes}
        return self.request("patch", f"{task.project_id}/tasks/{task.pk}/", payload, self.admin)

    def edge(self, predecessor, successor, kind, method="post", **extra):
        return self.request(method, f"{successor.project_id}/tasks/{successor.pk}/dependencies/",
                            {"predecessor_id": predecessor.pk, "dependency_type": kind, **extra}, self.admin)

    def state(self, task, code, user=None):
        return self.request("post", f"{task.project_id}/tasks/{task.pk}/state/", {"state_code": code}, user or self.admin)

    def test_day_schedule_roundtrip_and_date_edit_changes_computed_revision(self):
        project = self.project()
        task = self.task(project, start_date=str(self.today), due_date=str(self.today + timedelta(days=5)))
        original_revision = calendar_revision(task)
        self.assertEqual(schedule_value(task), self.day(0, 5))
        response = self.patch_task(task, start_date=str(self.today + timedelta(days=1)), due_date=str(self.today + timedelta(days=1)))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["schedule"], self.day(1, 1))
        task.refresh_from_db()
        self.assertNotEqual(response.json()["calendar_revision"], str(original_revision))
        self.assertEqual(response.json()["calendar_revision"], str(calendar_revision(task)))

    def test_hour_precision_timezone_and_mixed_representation_rejected(self):
        project = self.project()
        for schedule in [
            {**self.day(0, 1), "precision": "hour", "start": f"{self.today}T09:00:00-05:00"},
            {**self.day(0, 1), "timezone": "UTC"},
            {**self.day(0, 1), "start": f"{self.today}T09:00:00"},
        ]:
            result = self.request("post", f"{project.pk}/tasks/", self.task_payload(schedule=schedule), self.admin)
            self.assertEqual(result.status_code, 400, result.content)
        result = self.request("post", f"{project.pk}/tasks/", self.task_payload(schedule=self.day(0, 1), start_date=str(self.today)), self.admin)
        self.assertEqual(result.status_code, 400)
        self.assertFalse(Task.objects.exists())

    def test_day_nullable_metadata_edit_and_empty_execution(self):
        task = self.task(self.project(), due_date=None)
        self.assertEqual(schedule_value(task), self.day(0))
        snapshot = self.request("get", f"{task.project_id}/tasks/{task.pk}/", user=self.admin).json()["task"]
        self.assertEqual(snapshot["execution"], {"started_at": None, "finished_at": None, "historical_unknown": False})
        revision = snapshot["calendar_revision"]
        result = self.request("patch", f"{task.project_id}/tasks/{task.pk}/", {"name": "Solo nombre"}, self.admin)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["calendar_revision"], revision)

    def test_dependency_types_validate_date_edits_inclusively(self):
        cases = [
            ("FS", (5, 10), (11, 12), (10, 12), (12, 13)),
            ("SS", (5, 10), (5, 12), (4, 12), (6, 12)),
            ("FF", (5, 10), (0, 10), (0, 9), (0, 11)),
            ("SF", (5, 10), (0, 5), (0, 4), (0, 6)),
        ]
        for kind, predecessor_days, successor_days, invalid_days, valid_days in cases:
            with self.subTest(kind=kind):
                project = self.project()
                predecessor = self.task(project, start_date=str(self.today + timedelta(days=predecessor_days[0])),
                                        due_date=str(self.today + timedelta(days=predecessor_days[1])))
                successor = self.task(project, start_date=str(self.today + timedelta(days=successor_days[0])),
                                      due_date=str(self.today + timedelta(days=successor_days[1])))
                self.assertEqual(self.edge(predecessor, successor, kind).status_code, 201)
                response = self.patch_task(successor, start_date=str(self.today + timedelta(days=invalid_days[0])),
                                           due_date=str(self.today + timedelta(days=invalid_days[1])))
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(response.json()["code"], "dependency_constraint")
                successor.refresh_from_db()
                self.assertEqual((successor.start_date, successor.due_date), (self.today + timedelta(days=successor_days[0]), self.today + timedelta(days=successor_days[1])))
                response = self.patch_task(successor, start_date=str(self.today + timedelta(days=valid_days[0])),
                                           due_date=str(self.today + timedelta(days=valid_days[1])))
                self.assertEqual(response.status_code, 200, response.content)

    def test_missing_extremes_are_rejected_when_the_edge_was_valid(self):
        project = self.project()
        predecessor = self.task(project, start_date=str(self.today + timedelta(days=5)), due_date=str(self.today + timedelta(days=10)))
        successor = self.task(project, start_date=str(self.today + timedelta(days=11)), due_date=str(self.today + timedelta(days=12)))
        self.assertEqual(self.edge(predecessor, successor, "FS").status_code, 201)
        response = self.patch_task(predecessor, due_date=None)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["code"], "dependency_constraint")
        finisher = self.task(project, start_date=str(self.today), due_date=str(self.today + timedelta(days=3)))
        conditional = self.task(project, start_date=str(self.today), due_date=str(self.today + timedelta(days=4)))
        self.assertEqual(self.edge(finisher, conditional, "FF").status_code, 201)
        response = self.patch_task(conditional, due_date=None)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["code"], "dependency_constraint")

    def test_state_changes_ignore_dependencies_and_do_not_store_execution(self):
        project = self.project()
        predecessor = self.task(project, start_date=str(self.today + timedelta(days=10)), due_date=str(self.today + timedelta(days=10)))
        successor = self.task(project, start_date=str(self.today), due_date=str(self.today + timedelta(days=1)))
        self.assertEqual(self.edge(predecessor, successor, "FS").status_code, 201)
        self.assertEqual(self.state(successor, "EN_CURSO").status_code, 200)
        successor.refresh_from_db()
        self.assertEqual(successor.state_code, "EN_CURSO")
        self.assertEqual(successor.progress, 0)
        snapshot = self.request("get", f"{project.pk}/tasks/{successor.pk}/", user=self.admin).json()["task"]
        self.assertEqual(snapshot["execution"], {"started_at": None, "finished_at": None, "historical_unknown": False})
        for code in ("EN_CURSO", "EN_REVISION", "COMPLETADA"):
            self.assertEqual(self.state(predecessor, code).status_code, 200)
        predecessor.refresh_from_db()
        self.assertEqual((predecessor.state_code, predecessor.progress), ("COMPLETADA", 100))
        self.assertEqual(self.state(successor, "EN_REVISION").status_code, 200)

    def test_graph_permissions_cycles_duplicates_scope_and_explicit_type(self):
        project = self.project()
        a, b, c = [self.task(project) for _ in range(3)]
        for source, target in [(a, b), (b, c)]:
            self.assertEqual(self.edge(source, target, "SS").status_code, 201)
        for source, target in [(c, a), (a, b), (a, a)]:
            self.assertEqual(self.edge(source, target, "SS").status_code, 400)
        foreign = self.task(self.project())
        self.assertEqual(self.edge(foreign, a, "SS").status_code, 404)
        child = self.task(project, parent_id=a.pk)
        self.assertEqual(self.edge(child, c, "SS").status_code, 201)
        for user in [self.worker, self.outsider]:
            result = self.request("post", f"{project.pk}/tasks/{b.pk}/dependencies/", {"predecessor_id": a.pk, "dependency_type": "SS"}, user)
            self.assertEqual(result.status_code, 403)
        result = self.request("post", f"{project.pk}/tasks/{a.pk}/dependencies/", {"predecessor_id": c.pk}, self.admin)
        self.assertEqual(result.status_code, 400)

    def test_legacy_dependency_stays_informative_and_conversion_preserves_type(self):
        project = self.project()
        a, b = [self.task(project) for _ in range(2)]
        if connection.vendor == "mysql":
            return
        TaskDependency.objects.create(project=project, predecessor=a, successor=b)
        snapshot = self.request("get", f"{project.pk}/tasks/{b.pk}/", user=self.admin).json()["task"]
        self.assertTrue(snapshot["dependency_links"][0]["legacy"])
        self.assertIsNone(snapshot["dependency_links"][0]["type"])
        response = self.edge(a, b, "SS", "patch", expected_type=None)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(TaskDependency.objects.get(project=project, predecessor=a, successor=b).dependency_type, "SS")
        self.assertEqual(self.edge(a, b, "FF", "patch", expected_type=None).status_code, 409)

    def test_movement_endpoint_changes_state_without_dependency_gate(self):
        project = self.project()
        predecessor = self.task(project, start_date=str(self.today), due_date=str(self.today + timedelta(days=1)))
        successor = self.task(project, start_date=str(self.today + timedelta(days=2)), due_date=str(self.today + timedelta(days=3)))
        self.assertEqual(self.edge(predecessor, successor, "FS").status_code, 201)
        snapshot = self.request("get", f"{project.pk}/tasks/{successor.pk}/", user=self.admin).json()["task"]
        response = self.request("post", f"{project.pk}/tasks/{successor.pk}/move/",
                                {"state_code": "EN_CURSO", "before_id": None, "expected_revision": snapshot["move_revision"]}, self.admin)
        self.assertEqual(response.status_code, 200, response.content)
        successor.refresh_from_db()
        self.assertEqual(successor.state_code, "EN_CURSO")

    def test_day_intent_replays_current_calendar_without_double_audit(self):
        task = self.task(self.project())
        payload = {"schedule": self.day(1, 5), "expected_calendar_revision": str(calendar_revision(task)), "calendar_intent_id": str(uuid4())}
        path = f"{task.project_id}/tasks/{task.pk}/"
        first = self.request("patch", path, payload, self.admin)
        self.assertEqual(first.status_code, 200, first.content)
        count = TaskActivity.objects.count()
        self.assertEqual(self.request("patch", path, payload, self.admin).status_code, 200)
        self.assertEqual(TaskActivity.objects.count(), count)
        self.assertEqual(self.patch_task(task, schedule=self.day(2, 6)).status_code, 200)
        repeated = self.request("patch", path, payload, self.admin)
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json()["schedule"], self.day(2, 6))
        self.assertTrue(repeated.json()["calendar_receipt"]["replayed"])

    def test_family_bounds_without_cascade(self):
        project = self.project()
        parent = self.task(project, start_date=str(self.today), due_date=str(self.today + timedelta(days=12)))
        child = self.task(project, parent_id=parent.pk, start_date=str(self.today + timedelta(days=1)), due_date=str(self.today + timedelta(days=10)))
        response = self.patch_task(child, schedule=self.day(11, 13))
        self.assertEqual(response.status_code, 400)
        response = self.patch_task(parent, start_date=str(self.today + timedelta(days=2)), due_date=str(self.today + timedelta(days=12)))
        self.assertEqual(response.status_code, 400)
        parent.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual(parent.start_date, self.today)
        self.assertEqual(child.start_date, self.today + timedelta(days=1))

    def test_both_extremes_change_and_null_due_recovers(self):
        task = self.task(self.project(), start_date=str(self.today), due_date=str(self.today + timedelta(days=10)))
        original_revision = calendar_revision(task)
        response = self.patch_task(task, schedule=self.day(1, 12))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotEqual(response.json()["calendar_revision"], str(original_revision))
        self.assertEqual(response.json()["schedule"], self.day(1, 12))
        response = self.patch_task(task, due_date=None)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["schedule"]["end"])
        response = self.patch_task(task, due_date=str(self.today))
        self.assertEqual(response.status_code, 400)
        response = self.patch_task(task, schedule=self.day(1, 11))
        self.assertEqual(response.status_code, 200)

    def test_state_reassignment_updates_progress_and_history_without_execution(self):
        project = self.project()
        task = self.task(project)
        previous = [
            {"code": "PENDIENTE", "name": "Pendiente", "category": "not_started", "tema_id": 6},
            {"code": "EN_CURSO", "name": "En curso", "category": "active", "tema_id": 2},
        ]
        before = TaskActivity.objects.count()
        with audit_actor(self.admin), transaction.atomic():
            from apps.projects.services.statuses import reassign_tasks
            reassign_tasks(project, previous, previous, {"PENDIENTE": "EN_CURSO"})
        task.refresh_from_db()
        self.assertEqual(task.state_code, "EN_CURSO")
        self.assertEqual(task.progress, 0)
        self.assertEqual(TaskActivity.objects.count(), before + 1)

    def test_completed_task_keeps_state_and_parent_when_dates_change(self):
        cases = [
            ("FS", (0, 1), (2, 5), 6),
            ("SS", (0, 10), (0, 5), 6),
            ("FF", (0, 5), (0, 6), 7),
            ("SF", (2, 10), (0, 3), 4),
        ]
        for kind, predecessor_days, child_days, new_due in cases:
            with self.subTest(kind=kind):
                project = self.project()
                predecessor = self.task(project, start_date=str(self.today + timedelta(days=predecessor_days[0])),
                                        due_date=str(self.today + timedelta(days=predecessor_days[1])))
                parent = self.task(project)
                child = self.task(project, parent_id=parent.pk, start_date=str(self.today + timedelta(days=child_days[0])),
                                  due_date=str(self.today + timedelta(days=child_days[1])))
                for code in ("EN_CURSO", "EN_REVISION", "COMPLETADA"):
                    self.assertEqual(self.state(child, code).status_code, 200)
                self.assertEqual(self.edge(predecessor, child, kind).status_code, 201)
                child.refresh_from_db()
                before = (child.state_code, child.parent_id)
                result = self.patch_task(child, due_date=str(self.today + timedelta(days=new_due)))
                self.assertEqual(result.status_code, 200, result.content)
                child.refresh_from_db()
                self.assertEqual((child.state_code, child.parent_id), before)
                self.assertEqual(TaskDependency.objects.get(project=project, predecessor=predecessor, successor=child).dependency_type, kind)
                snapshot = self.request("get", f"{project.pk}/tasks/{child.pk}/", user=self.admin).json()["task"]
                self.assertTrue(snapshot["permissions"]["dependencies"])
                self.assertEqual(snapshot["execution"], {"started_at": None, "finished_at": None, "historical_unknown": False})

    def test_completed_nested_parent_dates_keep_child_and_state(self):
        project = self.project()
        parent = self.task(project)
        hello = self.task(project, parent_id=parent.pk)
        child = self.task(project, parent_id=hello.pk, due_date=None)
        for code in ("EN_CURSO", "EN_REVISION", "COMPLETADA"):
            self.assertEqual(self.state(hello, code).status_code, 200)
        hello.refresh_from_db()
        before = (hello.state_code, hello.parent_id)
        child_before = Task.objects.filter(pk=child.pk).values().get()
        result = self.patch_task(hello, due_date=str(self.today + timedelta(days=2)))
        self.assertEqual(result.status_code, 200, result.content)
        hello.refresh_from_db()
        self.assertEqual(hello.due_date, self.today + timedelta(days=2))
        self.assertEqual((hello.state_code, hello.parent_id), before)
        self.assertEqual(Task.objects.filter(pk=child.pk).values().get(), child_before)
        result = self.patch_task(hello, start_date=str(self.today + timedelta(days=1)))
        self.assertEqual(result.status_code, 400, result.content)
        hello.refresh_from_db()
        self.assertEqual(hello.start_date, self.today)
        self.assertEqual((hello.state_code, hello.parent_id), before)

    def test_incompatible_existing_edge_does_not_block_fixing_dates_but_then_validates(self):
        project = self.project()
        predecessor = self.task(project, start_date=str(self.today + timedelta(days=5)), due_date=str(self.today + timedelta(days=14)))
        successor = self.task(project, start_date=str(self.today + timedelta(days=9)), due_date=str(self.today + timedelta(days=10)))
        self.assertEqual(self.edge(predecessor, successor, "FS").status_code, 201)
        self.assertEqual(self.patch_task(predecessor, due_date=str(self.today + timedelta(days=8))).status_code, 200)
        response = self.patch_task(successor, start_date=str(self.today + timedelta(days=8)))
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["code"], "dependency_constraint")
        self.assertEqual(self.patch_task(successor, start_date=str(self.today + timedelta(days=10))).status_code, 200)

    def test_delete_receipt_restores_original_type_and_validates_actor_direction_and_expiry(self):
        project = self.project()
        a, b, c = self.task(project), self.task(project), self.task(project)
        path = f"{project.pk}/tasks/{b.pk}/dependencies/"
        for kind in ("FS", "SS", "FF", "SF", None):
            with self.subTest(kind=kind):
                if kind is None:
                    from apps.projects.services.dependency_undo import restoring_legacy
                    with restoring_legacy(True):
                        TaskDependency.objects.create(project=project, predecessor=a, successor=b)
                else:
                    self.assertEqual(self.edge(a, b, kind).status_code, 201)
                removed = self.request("delete", path, {"predecessor_id": a.pk}, self.admin)
                self.assertEqual(removed.status_code, 204, removed.content)
                self.assertFalse(TaskDependency.objects.filter(predecessor=a, successor=b).exists())
                token = removed["X-GM-Dependency-Undo"]
                self.assertIn("X-GM-Dependency-Undo", removed["Access-Control-Expose-Headers"])
                self.assertIn("X-GM-Dependency-Undo-Expires", removed["Access-Control-Expose-Headers"])
                self.assertLessEqual(int(removed["X-GM-Dependency-Undo-Expires"]), (timezone.now().timestamp() + 10) * 1000)
                payload = {"predecessor_id": a.pk, "undo_token": token}
                self.assertEqual(self.request("post", path, {**payload, "undo_token": token + "invalid"}, self.admin).status_code, 400)
                self.assertEqual(self.request("post", path, {**payload, "predecessor_id": c.pk}, self.admin).status_code, 400)
                with patch("apps.projects.services.dependency_undo.timezone.now", return_value=timezone.now() + timedelta(seconds=11)):
                    self.assertEqual(self.request("post", path, payload, self.admin).status_code, 400)
                self.assertEqual(self.request("post", path, payload, self.worker).status_code, 403)
                restored = self.request("post", path, payload, self.admin)
                self.assertEqual(restored.status_code, 201, restored.content)
                self.assertEqual(TaskDependency.objects.get(predecessor=a, successor=b).dependency_type, kind)
                self.assertEqual(self.request("post", path, payload, self.admin).status_code, 400)
                self.assertEqual(self.edge(b, a, "FS").status_code, 400)
                self.assertEqual(self.request("delete", path, {"predecessor_id": a.pk}, self.admin).status_code, 204)
                if connection.vendor == "mysql":
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT @gm_dependency_restore")
                        self.assertNotEqual(cursor.fetchone()[0], 1)
