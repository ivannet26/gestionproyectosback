from importlib import import_module
from django.db import migrations


historical = import_module("apps.projects.migrations.0023_quick_tasks")
names = ("0023_quick_tasks", "0024_quick_tasks")


class QuickTaskSchema(migrations.operations.base.Operation):
    reversible = False

    def state_forwards(self, app_label, state):
        for operation in historical.Migration.operations:
            operation.state_forwards(app_label, state)

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        db = schema_editor.connection
        if db.vendor != "mysql":
            raise RuntimeError("La conciliación requiere MySQL.")
        with db.cursor() as cursor:
            cursor.execute("SELECT name FROM django_migrations WHERE app=%s AND name IN (%s,%s)", [app_label, *names])
            recorded = bool(cursor.fetchall())
            schema = db.introspection
            tables = set(schema.table_names(cursor))
            models = [to_state.apps.get_model(app_label, name) for name in ("TaskFavorite", "RelationOption", "QuickTaskOperation")]
            expected = {model._meta.db_table for model in models}
            favorite = to_state.apps.get_model(app_label, "ProjectFavorite")._meta.db_table
            favorite_columns = {col.name for col in schema.get_table_description(cursor, favorite)}
            if recorded:
                if not expected <= tables or "added_at" not in favorite_columns:
                    raise RuntimeError("El historial de acciones rápidas no coincide con las tablas físicas.")
                for model in models:
                    columns = {col.name: col for col in schema.get_table_description(cursor, model._meta.db_table)}
                    keys = schema.get_constraints(cursor, model._meta.db_table)
                    for field in model._meta.local_fields:
                        if field.column not in columns or bool(columns[field.column].null_ok) != field.null:
                            raise RuntimeError(f"Columna incompatible en {model._meta.db_table}: {field.column}")
                    for key in model._meta.constraints:
                        if not keys.get(key.name, {}).get("unique") or keys[key.name]["columns"] != [
                            model._meta.get_field(name).column for name in key.fields
                        ]:
                            raise RuntimeError(f"Restricción incompatible: {key.name}")
                cursor.execute("SELECT DATA_TYPE, IS_NULLABLE FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name='actividad' AND column_name='fecha_inicio'")
                if cursor.fetchone() != ("date", "YES"):
                    raise RuntimeError("El historial de acciones rápidas requiere un inicio opcional.")
                cursor.execute("SELECT ROUTINE_DEFINITION FROM information_schema.routines WHERE routine_schema=DATABASE() AND routine_name=%s", [historical.ROUTINE])
                row = cursor.fetchone()
                normalize = import_module("apps.projects.migrations.0021_record_dependencies_without_retroactive_validation").body
                if not row or not row[0] or normalize(row[0]) != normalize((historical.SQL / f"{historical.ROUTINE}.0023.sql").read_text(encoding="utf8")):
                    raise RuntimeError("La rutina no coincide con las acciones rápidas registradas.")
                return
            if expected & tables or "added_at" in favorite_columns:
                raise RuntimeError("Acciones rápidas parcialmente instaladas. Inspecciona el respaldo antes del reintento.")
        historical.Migration(names[0], app_label).apply(from_state.clone(), schema_editor)


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("proyectos", "0025_task_schema_bridge")]
    operations = [QuickTaskSchema()]
