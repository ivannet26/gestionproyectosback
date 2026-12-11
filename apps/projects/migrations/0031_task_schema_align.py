from django.db import migrations


class Migration(migrations.Migration):
    """Aligns the Task state with the 13-column `actividad` table and merges the
    two branches left by 0ab1f0d (no database operations: the physical schema
    already matches)."""

    dependencies = [
        ("proyectos", "0027_update_dependency_triggers"),
        ("proyectos", "0030_project_lifecycle"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.RemoveField(model_name="task", name="phase_id"),
                migrations.RemoveField(model_name="task", name="calendar_revision"),
                migrations.RemoveField(model_name="task", name="calendar_precision"),
                migrations.RemoveField(model_name="task", name="start_time"),
                migrations.RemoveField(model_name="task", name="due_time"),
                migrations.RemoveField(model_name="task", name="actual_started_at"),
                migrations.RemoveField(model_name="task", name="actual_finished_at"),
                migrations.RemoveField(model_name="task", name="reason"),
                migrations.RemoveField(model_name="task", name="archived"),
            ],
        ),
    ]
