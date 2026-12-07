from datetime import date, timedelta

from django.utils import timezone
from rest_framework import serializers


class DashboardQuerySerializer(serializers.Serializer):
    start = serializers.DateField(required=False, help_text="Primer día de la serie, en Lima.")
    end = serializers.DateField(required=False, help_text="Último día incluido. Por defecto, hoy.")
    project_id = serializers.IntegerField(min_value=1, required=False)
    area_id = serializers.IntegerField(min_value=1, required=False)
    responsible_id = serializers.IntegerField(min_value=1, required=False)

    def validate(self, attrs):
        end = attrs.setdefault("end", timezone.localdate())
        if end.year < 1000 or end == date.max:
            raise serializers.ValidationError({"end": "Fecha fuera del intervalo admitido."})
        start = attrs.setdefault("start", max(date(1000, 1, 1), end - timedelta(days=29)))
        if start > end or (end - start).days >= 366 or start.year < 1000:
            raise serializers.ValidationError({"start": "Indica un periodo de 1 a 366 días."})
        return attrs


class DashboardKpisSerializer(serializers.Serializer):
    active_projects = serializers.IntegerField(help_text="Proyectos visibles en estado EN_CURSO.")
    progress_percent = serializers.FloatField(allow_null=True, help_text="Media del avance registrado de cada tarea o subtarea no cancelada, con idéntico peso.")
    progress_task_count = serializers.IntegerField()
    pending_tasks = serializers.IntegerField(help_text="Trabajo no terminal en proyectos que siguen abiertos.")
    overdue_tasks = serializers.IntegerField()
    blocked_tasks = serializers.IntegerField(help_text="Pendientes en estado BLOQUEADA.")


class DashboardDaySerializer(serializers.Serializer):
    date = serializers.DateField()
    created = serializers.IntegerField()
    completed = serializers.IntegerField(help_text="Tareas distintas completadas ese día, por fin real o transición histórica acreditada. Incluye cierres anteriores a una reapertura.")


class DashboardStateSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    count = serializers.IntegerField()


class DashboardProjectSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    area_id = serializers.IntegerField()
    state_code = serializers.CharField()
    task_count = serializers.IntegerField()
    progress_task_count = serializers.IntegerField()
    progress_percent = serializers.FloatField(allow_null=True)


class DashboardWorkCountSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    count = serializers.IntegerField()


class DashboardWorkloadSerializer(serializers.Serializer):
    areas = DashboardWorkCountSerializer(many=True, help_text="Tareas pendientes por área propietaria del proyecto.")
    responsibles = DashboardWorkCountSerializer(many=True, help_text="Una participación por persona y tarea pendiente.")


class DashboardDeadlinesSerializer(serializers.Serializer):
    assessed = serializers.IntegerField(help_text="Tareas actualmente completadas con fin real en el periodo, comparado con su vencimiento registrado.")
    on_time = serializers.IntegerField()
    percent = serializers.FloatField(allow_null=True)
    without_deadline = serializers.IntegerField()
    uncertain_precision = serializers.IntegerField(help_text="Fines cuyo día coincide con el límite y cuya precisión histórica impide determinar la puntualidad.")
    without_finish_evidence = serializers.IntegerField(help_text="Completadas sin marca de fin real en todo el alcance, excluidas del cálculo de cumplimiento.")


class DashboardTaskSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    project_id = serializers.IntegerField()
    name = serializers.CharField()
    due_date = serializers.DateField(allow_null=True)
    due_time = serializers.TimeField(allow_null=True)
    calendar_precision = serializers.CharField(allow_null=True)


class DashboardQueueSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    items = DashboardTaskSerializer(many=True, help_text="Hasta diez tareas por vencimiento.")


class DashboardAttentionSerializer(serializers.Serializer):
    upcoming = DashboardQueueSerializer(help_text="Próximos siete días naturales, incluido hoy.")
    blocked_or_conditioned = DashboardQueueSerializer()
    unassigned = DashboardQueueSerializer()
    unscheduled = DashboardQueueSerializer()


class DashboardStatisticsSerializer(serializers.Serializer):
    as_of = serializers.DateTimeField()
    start = serializers.DateField()
    end = serializers.DateField()
    kpis = DashboardKpisSerializer()
    timeline = DashboardDaySerializer(many=True)
    states = DashboardStateSerializer(many=True)
    projects = DashboardProjectSerializer(many=True)
    workload = DashboardWorkloadSerializer()
    deadlines = DashboardDeadlinesSerializer()
    attention = DashboardAttentionSerializer()
