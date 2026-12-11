import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from importlib import import_module
from pathlib import Path
from threading import Event

from django.apps import apps
from django.db import connection, transaction
from rest_framework.exceptions import ValidationError

from apps.publications.models import ProjectPublication, PublicationAssignment, PublicationRequirement, PublicationState
from apps.publications.services import publication_queryset
from apps.teams.models import Team, TeamMember
from apps.workers.models import WorkerArea
from ..models import Project, ProjectMember, ProjectState, ProjectTaskStatus, ProjectTeam, Task, TaskState
from ..services.lifecycle import set_project_lifecycle
from ..services.tasks import create_task
from . import test_performance as fixtures
from . import test_projects


class ProjectLifecycleTests(unittest.TestCase):
    base = fixtures.PerformanceRegressionTests
    tables = [*base.tables, ProjectPublication, PublicationRequirement, PublicationAssignment]
    project = base.project

    @classmethod
    def setUpClass(cls):
        if connection.vendor != "mysql":
            raise unittest.SkipTest("Requiere el procedimiento de ciclo de vida de MySQL")
        cls.base.setUpClass.__func__(cls)
        cls.addClassCleanup(cls.base.tearDownClass.__func__, cls)
        auth_sql = Path(__file__).resolve().parents[2] / "authentication" / "migrations" / "sql"
        with connection.cursor() as c:
            c.execute("ALTER TABLE proyecto ADD motivo_cambio VARCHAR(500)")
            c.execute("CREATE TABLE transicion_proyecto (origen VARCHAR(20), destino VARCHAR(20), requiere_motivo BOOLEAN)")
            c.execute("INSERT INTO transicion_proyecto VALUES ('EN_CURSO','FINALIZADO',0)")
            c.execute("CREATE TABLE prueba_entregable (proyecto_id BIGINT, obligatorio BOOLEAN, estado_revision VARCHAR(20))")
            c.execute("CREATE VIEW v_estado_entregable AS SELECT * FROM prueba_entregable")
            c.execute("""CREATE VIEW v_actividad_hoja AS SELECT a.* FROM actividad a WHERE a.archivada=0
                         AND NOT EXISTS(SELECT 1 FROM actividad h WHERE h.padre_id=a.id)""")
            c.execute((auth_sql / "v_trabajador_area_autorizada.sql").read_text(encoding="utf-8"))
            c.execute((auth_sql / "sp_validar_supervisor.sql").read_text(encoding="utf-8"))
        cls.addClassCleanup(cls.drop_routines)
        with connection.schema_editor() as editor:
            import_module("apps.projects.migrations.0030_project_lifecycle").install(apps, editor)

    @staticmethod
    def drop_routines():
        with connection.cursor() as c:
            c.execute("DROP PROCEDURE IF EXISTS sp_cambiar_estado_proyecto")
            c.execute("DROP PROCEDURE sp_validar_supervisor")
            c.execute("DROP VIEW v_estado_entregable, v_actividad_hoja, v_trabajador_area_autorizada")
            c.execute("DROP TABLE transicion_proyecto, prueba_entregable")

    def setUp(self):
        self.fixture = test_projects.ProjectFlowTests()
        self.fixture.setUp()

    def tearDown(self):
        Task.objects.exclude(parent_id=None).update(parent_id=None)
        with connection.cursor() as c:
            c.execute("DELETE FROM prueba_entregable")
            for model in reversed(self.tables):
                c.execute(f"DELETE FROM {connection.ops.quote_name(model._meta.db_table)}")

    def get(self, path, role="admin"):
        return self.fixture.request("get", path.removeprefix("/api/projects/"), user=getattr(self.fixture, role))

    def state(self, project, role="admin"):
        projects = self.get("/api/projects/", role).json()["results"]
        row = next(p for p in projects if p["id"] == project.pk)
        detail = self.get(f"/api/projects/{project.pk}/", role)
        expected = (row["lifecycle_state"], row["sidebar_assigned"])
        self.assertEqual((detail.json()["lifecycle_state"], detail.json()["sidebar_assigned"]), expected)
        return expected

    def change(self, project, state, role="admin"):
        return self.fixture.request("patch", f"{project.pk}/lifecycle/", {"lifecycle_state": state},
                                    getattr(self.fixture, role))

    def test_direct_assignment_visibility_and_independent_availability(self):
        p = self.project()
        self.assertEqual(self.state(p, "worker"), ("available", False))
        Project.objects.filter(pk=p.pk).update(available=False)
        self.assertEqual(self.state(p), (None, False))
        self.assertEqual(self.change(p, "assigned").status_code, 400)
        self.assertEqual(self.change(p, "available").status_code, 200)
        other = self.fixture.account("colleague", "TRABAJADOR", self.fixture.area)
        member = ProjectMember.objects.create(project=p, worker=other.worker)
        self.assertEqual(self.state(p, "worker"), ("assigned", False))
        self.assertEqual(self.state(p), ("assigned", True))
        self.assertEqual(self.change(p, "available").status_code, 400)
        member.refresh_from_db()
        self.assertTrue(member.active)
        self.assertFalse(ProjectPublication.objects.exists())
        other.is_active = False
        other.save(update_fields=["is_active"])
        self.assertEqual(self.state(p), ("available", False))
        Project.objects.filter(pk=p.pk).update(confidential=True)
        self.assertEqual(self.get(f"/api/projects/{p.pk}/", "worker").status_code, 404)

    def test_team_requires_current_eligible_members(self):
        p = self.project()
        team = Team.objects.create(name="Planificación", area=p.area)
        ProjectTeam.objects.create(project=p, team=team)
        self.assertEqual(self.state(p), ("available", False))
        member = TeamMember.objects.create(team=team, worker=self.fixture.worker.worker,
                                           joined_date=self.fixture.today + timedelta(days=1))
        self.assertEqual(self.state(p), ("available", False))
        TeamMember.objects.filter(pk=member.pk).update(joined_date=self.fixture.today)
        self.assertEqual(self.state(p, "worker"), ("assigned", True))
        Team.objects.filter(pk=team.pk).update(active=False)
        self.assertEqual(self.state(p), ("available", False))
        Team.objects.filter(pk=team.pk).update(active=True)
        link = WorkerArea.objects.create(worker=member.worker, area=self.fixture.other_area)
        self.assertEqual(self.state(p), ("available", False))
        link.delete()
        TeamMember.objects.filter(pk=member.pk).update(left_date=self.fixture.today)
        self.assertEqual(self.state(p), ("available", False))

    def test_completion_uses_categories_and_all_live_descendants(self):
        p = self.project(state_code="EN_CURSO")
        self.assertEqual(self.change(p, "concluded", "worker").status_code, 403)
        Task.objects.create(project=p, name="Histórica", archived=True, state_code="PENDIENTE")
        self.assertEqual(self.change(p, "concluded").status_code, 400)
        for index, (code, name, category) in enumerate([("S_A", "Terminado", "closed"), ("S_B", "Cerrado", "done")]):
            TaskState.objects.create(code=code, name=code, terminal=True)
            ProjectTaskStatus.objects.create(project=p, code=code, name=name, category=category, position=index)
        parent = Task.objects.create(project=p, name="Principal", state_code="S_A")
        child = Task.objects.create(project=p, name="Subtarea", parent=parent, state_code="S_B")
        self.assertEqual(self.change(p, "concluded").status_code, 400)
        ProjectState.objects.create(code="FINALIZADO", name="Finalizado", terminal=True)
        publication = ProjectPublication.objects.create(
            project=p, title="Convocatoria", description="", vacancies=1, weekly_hours=4,
            opening_date=self.fixture.today, closing_date=self.fixture.today, state=PublicationState.OPEN,
        )
        Task.objects.filter(pk=child.pk).update(state_code="S_A")
        with connection.cursor() as c:
            c.execute("INSERT INTO prueba_entregable VALUES (%s,1,'PENDIENTE')", [p.pk])
        self.assertEqual(self.change(p, "concluded").status_code, 400)
        with connection.cursor() as c:
            c.execute("UPDATE prueba_entregable SET estado_revision='APROBADO' WHERE proyecto_id=%s", [p.pk])
        self.assertEqual(self.change(p, "concluded").json(), {"lifecycle_state": "concluded"})
        p.refresh_from_db()
        self.assertEqual(p.state_code, "FINALIZADO")
        self.assertTrue(p.available)
        self.assertEqual(self.state(p), ("concluded", False))
        self.assertEqual(self.change(p, "concluded").status_code, 200)
        self.assertEqual(self.change(p, "available").status_code, 400)
        self.assertEqual(self.fixture.request("post", f"{p.pk}/members/",
                         {"worker_ids": [self.fixture.worker.worker_id]}, self.fixture.admin).status_code, 400)
        publication.refresh_from_db()
        self.assertEqual(publication.state, PublicationState.OPEN)
        self.assertFalse(publication_queryset(self.fixture.worker).filter(pk=publication.pk).exists())
        dashboard = self.get("/api/projects/dashboard/statistics/")
        self.assertEqual(dashboard.json()["kpis"]["active_projects"], 0)
        self.assertEqual(dashboard.json()["projects"][0]["state_code"], "FINALIZADO")
        overview = self.get(f"/api/projects/{p.pk}/charts/")
        self.assertEqual(overview.status_code, 200)

    def test_archived_cancelled_and_unrecognized_targets(self):
        p = self.project(state_code="CANCELADO")
        self.assertEqual(self.state(p), ("cancelled", False))
        for target in ("concluded", "assigned", "available", "EN_CURSO"):
            self.assertEqual(self.change(p, target).status_code, 400)
        Project.objects.filter(pk=p.pk).update(archived=True)
        self.assertEqual(self.change(p, "concluded").status_code, 404)

    def test_project_transition_and_completion_evidence(self):
        p = self.project()
        leaf = Task.objects.create(project=p, name="Cerrada", state_code="COMPLETADA")
        self.assertEqual(self.change(p, "concluded").status_code, 400)
        Project.objects.filter(pk=p.pk).update(state_code="EN_CURSO")
        Task.objects.filter(pk=leaf.pk).update(state_code="CANCELADA")
        self.assertEqual(self.change(p, "concluded").status_code, 400)
        Task.objects.filter(pk=leaf.pk).update(state_code="COMPLETADA")
        self.assertEqual(self.change(p, "concluded").status_code, 200)

    def test_task_creation_and_conclusion_serialize_in_both_orders(self):
        admin = self.fixture.admin

        def create(project_id):
            return create_task(admin, project_id, {"name": "Pendiente", "parent_id": None, "state_code": "PENDIENTE"})

        def conclude(project_id):
            return set_project_lifecycle(admin, project_id, "concluded")

        def concurrent(action, project_id, waiting, resume=None):
            def observe(execute, sql, params, many, context):
                if "FOR UPDATE" in sql.upper() or sql.startswith("CALL sp_cambiar_estado_proyecto"):
                    waiting.set()
                    if resume and not resume.wait(10):
                        raise TimeoutError("No se liberó la operación concurrente")
                return execute(sql, params, many, context)

            try:
                with connection.execute_wrapper(observe):
                    return action(project_id)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            for index, (first, second) in enumerate([(create, conclude), (conclude, create)]):
                p = self.project(index, state_code="EN_CURSO")
                Task.objects.create(project=p, name="Cerrada", state_code="COMPLETADA")
                waiting = Event()
                if first == create:
                    with transaction.atomic():
                        first(p.pk)
                        result = pool.submit(concurrent, second, p.pk, waiting)
                        self.assertTrue(waiting.wait(5))
                else:
                    resume = Event()
                    result = pool.submit(concurrent, second, p.pk, waiting, resume)
                    try:
                        self.assertTrue(waiting.wait(5))
                        first(p.pk)
                    finally:
                        resume.set()
                with self.assertRaises(ValidationError):
                    result.result(timeout=10)
                p.refresh_from_db()
                self.assertEqual(p.state_code == "FINALIZADO", first == conclude)
                self.assertEqual(Task.objects.filter(project=p, state_code="PENDIENTE").exists(), first == create)
