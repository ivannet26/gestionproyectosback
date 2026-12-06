from datetime import datetime, timezone
from importlib import import_module
import json
from pathlib import Path

from django.db import migrations, models, transaction


SQL = Path(__file__).parent / "sql"
SCHEDULING = import_module("apps.projects.migrations.0019_task_scheduling_dependencies")
DEPENDENCIES = import_module("apps.projects.migrations.0021_record_dependencies_without_retroactive_validation")
STATE_POLICY = import_module("apps.projects.migrations.0016_task_state_policy_consistency")
COLUMNS = {
    "fase_id": "BIGINT UNSIGNED NULL",
    "motivo_cambio": "VARCHAR(500) NULL",
    "archivada": "BOOLEAN NOT NULL DEFAULT 0 CHECK (archivada IN (0,1))",
    "calendario_revision": "BIGINT UNSIGNED NOT NULL DEFAULT 1 CHECK (calendario_revision BETWEEN 1 AND 9223372036854775807)",
    **SCHEDULING.FIELDS,
    "precision_calendario": "VARCHAR(4) NULL DEFAULT 'day'",
}
SOURCES = (
    "sp_registrar_auditoria.reconcile",
    "fn_regla_estado_actividad.0010",
    "sp_validar_estructura_actividad.0020",
    "gm_validar_limites_dependencia.0019",
    "gm_validar_dependencias_programacion.0020",
    "bu_actividad_estructura.0011",
    "gm_bu_actividad_calendario.0017",
    "gm_bi_programacion.0019",
    "gm_bu_programacion.0019",
    "gm_au_actividad_historial.0018",
    "gm_au_programacion_historial.0019",
)
SCHEDULE_KEYS = ("calendar_precision", "start_time", "due_time", "actual_started_at", "actual_finished_at")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_definers(cursor):
    for catalog, schema_column in (("TRIGGERS", "TRIGGER_SCHEMA"), ("VIEWS", "TABLE_SCHEMA")):
        cursor.execute(f"""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.{catalog} obj
                WHERE obj.{schema_column}=DATABASE()
                AND NOT EXISTS (
                    SELECT 1 FROM mysql.user account
                    WHERE CONCAT(account.User,'@',account.Host)=obj.DEFINER
                )
            )
        """)
        require(not cursor.fetchone()[0], "Hay objetos con DEFINER inexistente. Revisa sus permisos antes de migrar.")


def state_procedures(cursor):
    statements = {name: STATE_POLICY.source(name) for name in STATE_POLICY.NAMES}
    statements["sp_cambiar_estado_actividad"] = (SQL / "sp_cambiar_estado_actividad.0010.sql").read_text(encoding="utf8")
    missing = []
    for name, statement in statements.items():
        cursor.execute("SELECT SECURITY_TYPE FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE() AND ROUTINE_NAME=%s AND ROUTINE_TYPE='PROCEDURE'", [name])
        row = cursor.fetchone()
        if row is None:
            missing.append(statement)
            continue
        cursor.execute(f"SHOW CREATE PROCEDURE `{name}`")
        definition = dict(zip((col[0] for col in cursor.description), cursor.fetchone()))
        require(row == ("INVOKER",) and definition["Create Procedure"] and
                STATE_POLICY.normalized_definition(definition, name) ==
                STATE_POLICY.normalized_definition({"Create Procedure": statement}, name),
                f"La firma o la política de {name} requiere revisión.")
    return missing


def dependency_repairs(cursor):
    repairs = []
    for name in ("gm_bi_dependencia_tipo", "gm_bu_dependencia_tipo"):
        cursor.execute(f"SHOW CREATE TRIGGER `{name}`")
        meta = dict(zip((col[0] for col in cursor.description), cursor.fetchone()))
        ddl = meta["SQL Original Statement"]
        reference = (SQL / f"{name}.0020.sql").read_text(encoding="utf8")
        guard = " AND a.archivada=0"
        if DEPENDENCIES.body(ddl) == DEPENDENCIES.body(reference):
            continue
        require(DEPENDENCIES.body(ddl) == DEPENDENCIES.body(reference.replace(guard, "")),
                f"La regla de {name} requiere revisión.")
        cursor.execute("""SELECT n.TRIGGER_NAME FROM information_schema.TRIGGERS t
            JOIN information_schema.TRIGGERS n ON n.TRIGGER_SCHEMA=t.TRIGGER_SCHEMA
            AND n.EVENT_OBJECT_TABLE=t.EVENT_OBJECT_TABLE AND n.EVENT_MANIPULATION=t.EVENT_MANIPULATION
            AND n.ACTION_TIMING=t.ACTION_TIMING AND n.ACTION_ORDER=t.ACTION_ORDER+1
            WHERE t.TRIGGER_SCHEMA=DATABASE() AND t.TRIGGER_NAME=%s""", [name])
        following = cursor.fetchone()
        header = ddl[:ddl.index("BEGIN")]
        if following:
            header = header.replace("FOR EACH ROW", "FOR EACH ROW PRECEDES `" + following[0].replace("`", "``") + "`", 1)
        repairs.append((name, header + reference[reference.index("BEGIN"):],
                        [meta["sql_mode"], meta["character_set_client"], meta["collation_connection"]]))
    return repairs


def finish_rules(cursor, procedures, repairs):
    for statement in procedures:
        cursor.execute(statement)
    if repairs:
        cursor.execute("SELECT @@sql_mode,@@character_set_client,@@collation_connection")
        previous = cursor.fetchone()
        set_session = "SET SESSION sql_mode=%s, SESSION character_set_client=%s, SESSION collation_connection=%s"
        try:
            for name, statement, session in repairs:
                cursor.execute(set_session, session)
                cursor.execute(f"DROP TRIGGER `{name}`")
                cursor.execute(statement)
        finally:
            cursor.execute(set_session, previous)


def check_existing_structure(cursor):
    name = "sp_validar_estructura_actividad"
    cursor.execute("""SELECT ROUTINE_NAME FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE()
                      UNION ALL
                      SELECT TRIGGER_NAME FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE()""")
    present = {row[0] for row in cursor.fetchall()}
    required = {item.split(".")[0] for item in SOURCES} | {"bi_actividad_estructura"}
    require(required <= present, "La instalación de reglas está incompleta. Inspecciona el respaldo.")
    cursor.execute("SHOW CREATE PROCEDURE sp_validar_estructura_actividad")
    meta = dict(zip((column[0] for column in cursor.description), cursor.fetchone()))
    require(meta["Create Procedure"], "La cuenta de mantenimiento necesita consultar la rutina de estructura.")
    expected = {
        STATE_POLICY.normalized_definition({"Create Procedure": (SQL / f"{name}.{version}.sql").read_text(encoding="utf8")}, name)
        for version in ("0020", "0023")
    }
    require(STATE_POLICY.normalized_definition(meta, name) in expected,
            "La firma, seguridad o definición de la rutina de estructura requiere revisión.")


def recover_values(cursor):
    cursor.execute("""
        WITH latest AS (
            SELECT clave, nuevo, ROW_NUMBER() OVER (PARTITION BY clave ORDER BY id DESC) AS position_no
            FROM auditoria_evento WHERE entidad='actividad'
        )
        SELECT a.id, a.fecha_fin,
               JSON_CONTAINS_PATH(l.nuevo,'all','$.fase_id','$.archivada','$.motivo_cambio'),
               JSON_EXTRACT(l.nuevo,'$.fase_id'), JSON_EXTRACT(l.nuevo,'$.archivada'),
               JSON_EXTRACT(l.nuevo,'$.motivo_cambio'), SECOND(a.creado_en), SECOND(a.actualizado_en)
        FROM actividad a LEFT JOIN latest l ON l.clave=CAST(a.id AS CHAR) AND l.position_no=1
    """)
    tasks = {}
    for pk, due, covered, phase, archived, reason, created_second, updated_second in cursor.fetchall():
        require(covered and not (created_second or updated_second), "Revisa la cobertura histórica y la precisión de actividad.")
        archived = json.loads(archived)
        require(archived in (0, 1), "Valor histórico de archivado desconocido.")
        tasks[pk] = (due, json.loads(phase), archived, json.loads(reason), {})
    cursor.execute("""
        SELECT h.actividad_id,h.accion,h.campo,h.valor_nuevo
        FROM actividad_historial h JOIN actividad a ON a.id=h.actividad_id
        WHERE h.accion='created' OR (h.accion='changed' AND h.campo IN
            ('calendar_precision','start_time','due_time','actual_started_at','actual_finished_at'))
        ORDER BY h.id
    """)
    for pk, action, field, raw in cursor.fetchall():
        value = json.loads(raw) if raw is not None else None
        schedule = tasks[pk][-1]
        if action == "created":
            schedule.update({key: value[key] for key in SCHEDULE_KEYS if key in value})
        else:
            schedule[field] = value
    values = []
    for pk, (due, phase, archived, reason, schedule) in tasks.items():
        precision = schedule.get("calendar_precision")
        start, end = schedule.get("start_time"), schedule.get("due_time")
        valid = (precision in (None, "day") and start is None and end is None) or (
            precision == "hour" and start is not None and (end is None) == (due is None)
        )
        require(valid, "El calendario histórico y las fechas vigentes necesitan conciliación.")
        events = []
        for key in ("actual_started_at", "actual_finished_at"):
            stamp = schedule.get(key)
            if stamp is not None:
                stamp = datetime.fromisoformat(stamp)
                if stamp.tzinfo:
                    stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
            events.append(stamp)
        values.append((phase, archived, reason, precision, start, end, *events, pk))
    return values


def reconcile(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "mysql":
        return
    with connection.cursor() as cursor:
        SCHEDULING.maintained(connection)
        check_definers(cursor)
        procedures = state_procedures(cursor)
        repairs = dependency_repairs(cursor)
        cursor.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='actividad'")
        present = set(COLUMNS).intersection(row[0] for row in cursor.fetchall())
        if present == set(COLUMNS):
            check_existing_structure(cursor)
            finish_rules(cursor, procedures, repairs)
            return
        require(not present, "Esquema parcial: inspecciona y recupera el respaldo.")
        cursor.execute("SELECT DATA_TYPE,IS_NULLABLE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='actividad' AND COLUMN_NAME='fecha_inicio'")
        require(cursor.fetchone() == ("date", "NO"), "La fecha inicial difiere del origen de 0023.")
        cursor.execute("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND ((TABLE_NAME='proyecto_favorito' AND COLUMN_NAME='added_at') OR TABLE_NAME IN ('proyectos_taskfavorite','proyectos_relationoption','proyectos_quicktaskoperation'))")
        require(cursor.fetchone()[0] == 0, "Hay objetos parciales de acciones rápidas.")
        cursor.execute("SELECT ROUTINE_NAME FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE()")
        existing = {row[0] for row in cursor.fetchall()}
        names = {source.split(".")[0] for source in SOURCES}
        structure = "sp_validar_estructura_actividad"
        require(not (names & existing) - {structure}, "Hay rutinas previas que requieren revisión.")
        if structure in existing:
            cursor.execute("""SELECT SECURITY_TYPE, EXISTS (
                SELECT 1 FROM mysql.user u WHERE CONCAT(u.User,'@',u.Host)=r.DEFINER
            ) FROM information_schema.ROUTINES r WHERE ROUTINE_SCHEMA=DATABASE()
            AND ROUTINE_TYPE='PROCEDURE' AND ROUTINE_NAME=%s""", [structure])
            require(cursor.fetchone() == ("INVOKER", 1), "Revisa el propietario y la seguridad de la rutina de estructura.")
            cursor.execute("SHOW CREATE PROCEDURE sp_validar_estructura_actividad")
            definition = dict(zip((col[0] for col in cursor.description), cursor.fetchone()))
            expected = (SQL / f"{structure}.0020.sql").read_text(encoding="utf8")
            require(definition["Create Procedure"] and
                    STATE_POLICY.normalized_definition(definition, structure) ==
                    STATE_POLICY.normalized_definition({"Create Procedure": expected}, structure),
                    "La firma o la definición de la rutina de estructura requiere revisión.")
        cursor.execute("SELECT TRIGGER_NAME, ACTION_STATEMENT FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() AND EVENT_OBJECT_TABLE='actividad'")
        triggers = dict(cursor.fetchall())
        require(set(triggers) == {"actividad_tiempos_minuto_bi", "actividad_tiempos_minuto_bu"}, "Revisa los triggers existentes de actividad.")
        for definition in triggers.values():
            expected = "BEGIN SET NEW.creado_en = DATE_FORMAT(NEW.creado_en, '%Y-%m-%d %H:%i:00'); SET NEW.actualizado_en = DATE_FORMAT(NEW.actualizado_en, '%Y-%m-%d %H:%i:00'); END"
            require(DEPENDENCIES.body(definition) == DEPENDENCIES.body(expected), "La regla de minutos ha cambiado.")
        cursor.execute("SHOW CREATE VIEW v_actividad_hoja")
        view = cursor.fetchone()[1]
        require(view.endswith("where exists(select 1 from `actividad` `h` where (`h`.`padre_id` = `a`.`id`)) is false"), "La vista de hojas requiere revisión.")
        values = recover_values(cursor)
        cursor.execute("SELECT GREATEST(UNIX_TIMESTAMP(), COALESCE(MAX(GREATEST(expected_revision,COALESCE(applied_revision,0))),0)+1) FROM actividad_calendario_intento")
        revision = cursor.fetchone()[0]
        additions = ", ".join(f"ADD COLUMN {name} {kind}" for name, kind in COLUMNS.items())
        cursor.execute("ALTER TABLE actividad " + additions + """
            , ADD CONSTRAINT ck_actividad_precision CHECK (precision_calendario IN ('day','hour'))
            , ADD UNIQUE KEY uq_actividad_proyecto_fase_id (proyecto_id,fase_id,id)
            , ADD CONSTRAINT fk_actividad_27 FOREIGN KEY (proyecto_id,fase_id) REFERENCES fase(proyecto_id,id)
        """)
        with transaction.atomic(using=connection.alias):
            cursor.executemany("""
                UPDATE actividad SET fase_id=%s, archivada=%s, motivo_cambio=%s, precision_calendario=%s,
                hora_inicio_planificada=%s, hora_fin_planificada=%s, inicio_real_en=%s, fin_real_en=%s,
                calendario_revision=%s WHERE id=%s
            """, [(*row[:-1], revision, row[-1]) for row in values])
        cursor.execute("ALTER TABLE actividad ADD CONSTRAINT fk_actividad_28 FOREIGN KEY (proyecto_id,fase_id,padre_id) REFERENCES actividad(proyecto_id,fase_id,id)")
        for source in SOURCES:
            if source == f"{structure}.0020" and structure in existing:
                continue
            statement = (SQL / f"{source}.sql").read_text(encoding="utf8")
            if source == "bu_actividad_estructura.0011":
                statement = statement.replace("FOR EACH ROW", "FOR EACH ROW PRECEDES actividad_tiempos_minuto_bu", 1)
            cursor.execute(statement)
        cursor.execute("""CREATE TRIGGER bi_actividad_estructura BEFORE INSERT ON actividad FOR EACH ROW
            CALL sp_validar_estructura_actividad(NEW.id,NEW.proyecto_id,NEW.fase_id,NEW.padre_id,NEW.fecha_inicio,NEW.fecha_fin)""")
        cursor.execute(view.replace("CREATE ", "CREATE OR REPLACE ", 1) + """
            AND a.archivada=0 AND (a.fase_id IS NULL OR EXISTS
              (SELECT 1 FROM fase f WHERE f.id=a.fase_id AND f.proyecto_id=a.proyecto_id AND f.archivada=0))""")
        finish_rules(cursor, procedures, repairs)


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("proyectos", "0023_task_activity_schema_cleanup")]
    operations = [migrations.RunPython(reconcile), migrations.SeparateDatabaseAndState(state_operations=[
        migrations.AddField("task", "phase_id", models.PositiveBigIntegerField(null=True, db_column="fase_id")),
        migrations.AddField("task", "reason", models.CharField(max_length=500, null=True, db_column="motivo_cambio")),
        migrations.AddField("task", "archived", models.BooleanField(default=False, db_column="archivada")),
        migrations.AddField("task", "calendar_revision", models.PositiveBigIntegerField(default=1, db_column="calendario_revision")),
        migrations.AddField("task", "calendar_precision", models.CharField(max_length=4, null=True, default="day", db_column="precision_calendario")),
        migrations.AddField("task", "start_time", models.TimeField(null=True, db_column="hora_inicio_planificada")),
        migrations.AddField("task", "due_time", models.TimeField(null=True, db_column="hora_fin_planificada")),
        migrations.AddField("task", "actual_started_at", models.DateTimeField(null=True, db_column="inicio_real_en")),
        migrations.AddField("task", "actual_finished_at", models.DateTimeField(null=True, db_column="fin_real_en")),
    ])]
