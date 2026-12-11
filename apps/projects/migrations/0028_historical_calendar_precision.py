from importlib import import_module
from pathlib import Path
import re

from django.db import migrations


SQL = Path(__file__).parent / "sql"
OBJECTS = (
    ("PROCEDURE", "gm_validar_dependencias_programacion", "0020"),
    ("TRIGGER", "gm_bi_programacion", "0019"),
    ("TRIGGER", "gm_bu_programacion", "0019"),
)
DAY = re.compile(r"((?:\b\w+\.)?precision_calendario)='day'", re.I)


def include_unknown(match):
    return f"COALESCE({match[1]},'day')='day'"


def install(apps, schema_editor):
    db = schema_editor.connection
    import_module("apps.projects.migrations.0019_task_scheduling_dependencies").maintained(db)
    normalize = import_module("apps.projects.migrations.0021_record_dependencies_without_retroactive_validation").body
    with db.cursor() as c:
        c.execute("SELECT @@sql_mode,@@character_set_client,@@collation_connection")
        prior = c.fetchone()
        changes = []
        for kind, name, version in OBJECTS:
            c.execute(f"SHOW CREATE {kind} {name}")
            meta = dict(zip([col[0] for col in c.description], c.fetchone()))
            ddl = meta["SQL Original Statement" if kind == "TRIGGER" else "Create Procedure"]
            reference = (SQL / f"{name}.{version}.sql").read_text(encoding="utf8")
            if normalize(ddl) == normalize(DAY.sub(include_unknown, reference)):
                continue
            if normalize(ddl) != normalize(reference):
                raise RuntimeError(f"Definición inesperada en {name}. Inspecciona el objeto antes de continuar.")
            ddl = DAY.sub(include_unknown, ddl)
            if kind == "TRIGGER":
                c.execute("""SELECT other.TRIGGER_NAME FROM information_schema.triggers t
                    JOIN information_schema.triggers other ON other.trigger_schema=t.trigger_schema
                    AND other.event_object_table=t.event_object_table AND other.action_timing=t.action_timing
                    AND other.event_manipulation=t.event_manipulation AND other.action_order=t.action_order+1
                    WHERE t.trigger_schema=DATABASE() AND t.trigger_name=%s""", [name])
                following = c.fetchone()
                if following:
                    ddl = ddl.replace("FOR EACH ROW", "FOR EACH ROW PRECEDES " + db.ops.quote_name(following[0]), 1)
            changes.append((kind, name, ddl, [meta["sql_mode"], meta["character_set_client"], meta["collation_connection"]]))
        session_sql = "SET SESSION sql_mode=%s, SESSION character_set_client=%s, SESSION collation_connection=%s"
        try:
            for kind, name, ddl, settings in changes:
                c.execute(session_sql, settings)
                c.execute(f"DROP {kind} {name}")
                c.execute(ddl)
            c.execute("SELECT IS_NULLABLE FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name='actividad' AND column_name='precision_calendario'")
            if c.fetchone() == ("NO",):
                c.execute("ALTER TABLE actividad MODIFY precision_calendario VARCHAR(4) NULL DEFAULT 'day'")
        finally:
            c.execute(session_sql, prior)


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("proyectos", "0027_quick_tasks_dev"), ("proyectos", "0027_quick_tasks_main")]
    operations = [migrations.RunPython(install)]
