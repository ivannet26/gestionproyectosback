from hashlib import sha256
from importlib import import_module
from pathlib import Path

from django.db import DatabaseError, migrations


NAME = "sp_cambiar_estado_proyecto"
LEGACY_DIGEST = "d091f0d11669e701d46ee343927a2b1eb77bb14e31f091c1f79da423035deda8"
SOURCE = Path(__file__).parent / "sql" / f"{NAME}.0030.sql"
policy = import_module("apps.projects.migrations.0016_task_state_policy_consistency")


def install(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "mysql":
        raise RuntimeError("El ciclo de vida de proyectos requiere MySQL.")
    desired = SOURCE.read_text(encoding="utf-8")
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT ROUTINE_DEFINITION FROM information_schema.ROUTINES
            WHERE ROUTINE_SCHEMA=DATABASE() AND ROUTINE_TYPE='PROCEDURE' AND ROUTINE_NAME=%s
        """, [NAME])
        row = cursor.fetchone()
        if not row:
            cursor.execute(desired)
            return
        if not row[0]:
            raise RuntimeError("Se requiere acceso a la definición del procedimiento de proyecto.")
        original = policy.helpers.read_definition(cursor, "PROCEDURE", NAME)
        expected = policy.normalized_definition({"Create Procedure": desired}, NAME)
        current = policy.normalized_definition(original, NAME)
        if current == expected:
            return
        body = row[0].replace("\r\n", "\n")
        signature = current.split("begin", 1)[0]
        if (sha256(body.encode()).hexdigest() != LEGACY_DIGEST
                or signature != expected.split("begin", 1)[0]):
            raise RuntimeError("La definición de la transición de proyectos difiere de la versión revisada.")
        try:
            policy.helpers.recreate(cursor, NAME, policy.with_definer(desired, original, NAME), original)
        except DatabaseError:
            policy.helpers.recreate(cursor, NAME, original["Create Procedure"], original)
            raise


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("proyectos", "0029_task_creation_reason")]
    operations = [migrations.RunPython(install)]
