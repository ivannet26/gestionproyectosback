from copy import copy
from datetime import datetime

from django.db.models import Q
from rest_framework.exceptions import ValidationError

from ..models import Task, TaskDependency


TYPES = ("FS", "SS", "FF", "SF")
SCHEDULE_FIELDS = ("start_date", "due_date")


def schedule_value(task):
    return {
        "precision": "day",
        "start": task.start_date.isoformat() if task.start_date else None,
        "end": task.due_date.isoformat() if task.due_date else None,
        "timezone": "America/Lima",
    }


def parse_schedule(value):
    if value.get("precision") != "day":
        raise ValidationError({"schedule": "El calendario ahora solo admite fechas de día completo."})
    try:
        start = datetime.strptime(value["start"], "%Y-%m-%d").date()
        end = datetime.strptime(value["end"], "%Y-%m-%d").date() if value.get("end") else None
    except (ValueError, TypeError):
        raise ValidationError({"schedule": "Indica fechas YYYY-MM-DD."}) from None
    if end and end < start:
        raise ValidationError({"schedule": "La fecha final no puede preceder al inicio."})
    return {"start_date": start, "due_date": end}


def calendar_candidate(task, data):
    candidate = copy(task)
    fields = (
        parse_schedule(data["schedule"])
        if "schedule" in data
        else {key: data[key] for key in SCHEDULE_FIELDS if key in data}
    )
    for key, value in fields.items():
        setattr(candidate, key, value)
    validate_window(candidate)
    return candidate


def validate_window(task):
    if task.start_date is None:
        if task.due_date is not None:
            raise ValidationError({"schedule": "Define el inicio del intervalo."})
        return
    if task.due_date and task.due_date < task.start_date:
        raise ValidationError({"schedule": "La fecha final no puede preceder al inicio."})


def validate_family(project, task):
    if task.start_date is None:
        return
    if task.parent_id:
        parent = Task.objects.get(pk=task.parent_id)
        outside = (parent.start_date is not None and task.start_date < parent.start_date) or (
            parent.due_date and (task.start_date > parent.due_date or task.due_date and task.due_date > parent.due_date)
        )
        if outside:
            raise ValidationError({"schedule": "La propuesta debe quedar dentro del calendario del padre."})
    for child in Task.objects.filter(parent_id=task.pk) if task.pk else []:
        if child.start_date is None:
            continue
        outside = child.start_date < task.start_date or (
            task.due_date and (child.start_date > task.due_date or child.due_date and child.due_date > task.due_date)
        )
        if outside:
            raise ValidationError({"schedule": "La propuesta dejaría subtareas fuera del calendario del padre."})


def planned_window(task):
    return task.start_date, task.due_date


def edge_problems(predecessor, successor, kind):
    if kind is None:
        return []
    start, end = planned_window(predecessor)
    successor_start, successor_end = planned_window(successor)
    issues = []
    if kind in ("FS", "FF") and end is None:
        issues.append({"event": "planning", "detail": f"{kind}: define el fin del requisito antes de modificar el calendario."})
    if kind in ("FF", "SF") and successor_end is None:
        issues.append({"event": "planning", "detail": f"{kind}: define el fin de la tarea condicionada antes de modificar el calendario."})
    if issues:
        return issues
    if kind == "FS":
        invalid = successor_start <= end
    elif kind == "SS":
        invalid = successor_start < start
    elif kind == "FF":
        invalid = successor_end < end
    else:
        invalid = successor_end < start
    if invalid:
        issues.append({
            "event": "planning",
            "detail": f"{kind}: el extremo condicionado no puede preceder al requisito. Ajusta las fechas o revisa el tipo de dependencia.",
        })
    return issues


def validate_edge(predecessor, successor, kind):
    issues = edge_problems(predecessor, successor, kind)
    if issues:
        raise ValidationError({"code": "dependency_constraint", "detail": issues[0]["detail"], "restrictions": issues})


def validate_incident(task, *, previous):
    edges = TaskDependency.objects.filter(project_id=task.project_id, dependency_type__isnull=False).filter(
        Q(predecessor_id=task.pk) | Q(successor_id=task.pk)
    ).select_related("predecessor", "successor")
    for edge in edges:
        predecessor = task if edge.predecessor_id == task.pk else edge.predecessor
        successor = task if edge.successor_id == task.pk else edge.successor
        before_predecessor = previous if edge.predecessor_id == task.pk else edge.predecessor
        before_successor = previous if edge.successor_id == task.pk else edge.successor
        if not edge_problems(before_predecessor, before_successor, edge.dependency_type):
            validate_edge(predecessor, successor, edge.dependency_type)


def dependency_contract(edge):
    return {
        "predecessor_id": edge.predecessor_id,
        "successor_id": edge.successor_id,
        "type": edge.dependency_type,
        "legacy": edge.dependency_type is None,
        "conditions": [] if edge.dependency_type is None else [{
            "required_event": "finish" if edge.dependency_type[0] == "F" else "start",
            "conditioned_event": "start" if edge.dependency_type[1] == "S" else "finish",
        }],
    }
