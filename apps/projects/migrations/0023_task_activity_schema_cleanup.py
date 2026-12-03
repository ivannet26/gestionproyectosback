from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("proyectos", "0022_merge_20261116_1426"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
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
