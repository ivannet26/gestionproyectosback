from importlib import import_module

from django.db import migrations


TRIGGER = "gm_bi_actividad_motivo"
LEGACY_CHECK = (
    "((`estado_codigo` <> _utf8mb4'BLOQUEADA') or ((`motivo_cambio` is not null) "
    "and (char_length(trim(`motivo_cambio`)) > 0)))"
)
BODY = """BEGIN
    IF NEW.estado_codigo IN ('BLOQUEADA','CANCELADA')
       AND (NEW.motivo_cambio IS NULL OR NOT REGEXP_LIKE(NEW.motivo_cambio, '[^[:space:]]')) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Indica un motivo para crear la tarea en este estado.';
    END IF;
END"""


def install(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "mysql":
        raise RuntimeError("La migración del motivo de creación requiere MySQL.")
    import_module("apps.projects.migrations.0019_task_scheduling_dependencies").maintained(connection)
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT t.TABLE_NAME, c.CHECK_CLAUSE FROM information_schema.TABLE_CONSTRAINTS t
            JOIN information_schema.CHECK_CONSTRAINTS c USING (CONSTRAINT_SCHEMA, CONSTRAINT_NAME)
            WHERE t.CONSTRAINT_SCHEMA=DATABASE() AND t.CONSTRAINT_NAME='ck_actividad_bloqueo'
        """)
        check = cursor.fetchone()
        if check and (check[0] != "actividad" or check[1].replace("\\'", "'") != LEGACY_CHECK):
            raise RuntimeError("La restricción de bloqueo difiere de la versión revisada.")
        cursor.execute("""
            SELECT EVENT_OBJECT_TABLE, ACTION_TIMING, EVENT_MANIPULATION, ACTION_STATEMENT
            FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() AND TRIGGER_NAME=%s
        """, [TRIGGER])
        trigger = cursor.fetchone()
        if trigger:
            if trigger[:3] != ("actividad", "BEFORE", "INSERT") or trigger[3].split() != BODY.split():
                raise RuntimeError("El trigger de motivo de creación requiere revisión.")
        else:
            cursor.execute(f"CREATE TRIGGER {TRIGGER} BEFORE INSERT ON actividad FOR EACH ROW {BODY}")
        if check:
            cursor.execute("ALTER TABLE actividad DROP CHECK ck_actividad_bloqueo")


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("proyectos", "0028_historical_calendar_precision")]
    operations = [migrations.RunPython(install)]
