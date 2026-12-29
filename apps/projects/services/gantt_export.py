from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from math import floor

from django.db import transaction
from django.db.models import F, QuerySet
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.workers.models import Worker

from ..models import ProyectoEstado, Task, TaskAssignee, TaskDependency
from .access import project_for_user, tasks_for_user
from .charts import completion_percent


@dataclass(frozen=True, slots=True)
class GanttActivity:
    id: int
    wbs: str
    name: str
    depth: int
    parent_id: int | None
    has_children: bool
    state_name: str
    category: str | None
    assignees: tuple[str, ...]
    start_date: date | None
    due_date: date | None

    @property
    def duration_days(self) -> int | None:
        if self.start_date is None or self.due_date is None:
            return None
        return (self.due_date - self.start_date).days + 1


@dataclass(frozen=True, slots=True)
class GanttDependency:
    predecessor_id: int
    successor_id: int
    predecessor_wbs: str
    successor_wbs: str
    dependency_type: str | None


@dataclass(frozen=True, slots=True)
class GanttExport:
    project_id: int
    project_name: str
    project_start: date | None
    project_end: date | None
    schedule_start: date | None
    schedule_end: date | None
    activities: tuple[GanttActivity, ...]
    dependencies: tuple[GanttDependency, ...]
    closed_tasks: int
    subtasks: int

    @property
    def total_tasks(self) -> int:
        return len(self.activities)

    @property
    def completion_percent(self) -> float:
        return completion_percent(self.closed_tasks, self.total_tasks)

    @property
    def gantt_percent(self) -> int | None:
        return floor(self.completion_percent + 0.5) if self.total_tasks else None


def _hierarchy(branches: dict[int | None, list[int]]) -> Iterator[tuple[int, int | None, int, str]]:
    pending = [(None, "", enumerate(branches.get(None, ()), 1))]
    while pending:
        parent, prefix, siblings = pending[-1]
        item = next(siblings, None)
        if item is None:
            pending.pop()
            continue
        index, task_id = item
        code = f"{prefix}.{index}" if prefix else str(index)
        yield task_id, parent, len(pending) - 1, code
        if task_id in branches:
            pending.append((task_id, code, enumerate(branches[task_id], 1)))


def _activities(tasks: QuerySet[Task]) -> tuple[GanttActivity, ...]:
    ordered = tasks.order_by(F("manual_order__position").asc(nulls_last=True), "pk").values_list(
        "id", "parent_id", "name", "start_date", "due_date", "state_code", "estado__project_id",
        "estado__nombre", "estado__categoria", "responsible_id", "responsible__first_names",
        "responsible__last_names", "project_id", named=True,
    )
    rows = {row.id: row for row in ordered.iterator()}
    if not rows:
        return ()
    people = defaultdict(dict)
    assignments = TaskAssignee.objects.filter(task_id__in=rows.keys()).values_list(
        "task_id", "worker_id", "worker__first_names", "worker__last_names",
    )
    for task_id, worker_id, first, last in assignments.iterator():
        people[task_id][worker_id] = f"{first} {last}"

    branches = defaultdict(list)
    for row in rows.values():
        branches[row.parent_id if row.parent_id in rows else None].append(row.id)
    activities = []
    for task_id, parent, depth, code in _hierarchy(branches):
        row = rows.pop(task_id)
        assigned = people.pop(task_id, {})
        if row.responsible_id is not None:
            assigned[row.responsible_id] = f"{row.responsible__first_names} {row.responsible__last_names}"
        configured = row.estado__project_id == row.project_id
        if row.start_date and row.due_date and row.due_date < row.start_date:
            raise ValidationError("La fecha límite es anterior al inicio de una actividad.")
        activities.append(GanttActivity(
            id=task_id, wbs=code, name=row.name, depth=depth, parent_id=parent,
            has_children=task_id in branches,
            state_name=row.estado__nombre if configured else row.state_code,
            category=row.estado__categoria if configured else None,
            assignees=tuple(assigned[key] for key in sorted(assigned)),
            start_date=row.start_date, due_date=row.due_date,
        ))
    if rows:
        raise ValidationError("La jerarquía de actividades contiene un ciclo.")
    return tuple(activities)


def _dependencies(project_id: int, tasks: QuerySet[Task], codes: dict[int, str]) -> Iterator[GanttDependency]:
    if not codes:
        return
    links = TaskDependency.objects.filter(
        project_id=project_id, predecessor_id__in=tasks.values("pk"), successor_id__in=codes.keys(),
    ).exclude(predecessor_id=F("successor_id")).order_by("predecessor_id", "successor_id")
    for source, target, kind in links.values_list("predecessor_id", "successor_id", "dependency_type").iterator():
        if source in codes:
            yield GanttDependency(source, target, codes[source], codes[target], kind)


@transaction.atomic
def prepare_gantt_export(user: Worker, project_id: int) -> GanttExport:
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied("Se requiere una cuenta activa.")
    project = project_for_user(user, project_id)
    tasks = tasks_for_user(user, project)
    activities = _activities(tasks)
    codes = {}
    closed = subtasks = 0
    first = last = None
    for activity in activities:
        codes[activity.id] = activity.wbs
        closed += activity.category == ProyectoEstado.Categoria.CERRADO
        subtasks += activity.parent_id is not None
        for day in (activity.start_date, activity.due_date):
            if day is not None:
                first = day if first is None else min(first, day)
                last = day if last is None else max(last, day)
    return GanttExport(
        project_id=project.pk, project_name=project.name,
        project_start=project.start_date, project_end=project.end_date,
        schedule_start=first, schedule_end=last,
        activities=activities, dependencies=tuple(_dependencies(project.pk, tasks, codes)),
        closed_tasks=closed, subtasks=subtasks,
    )
