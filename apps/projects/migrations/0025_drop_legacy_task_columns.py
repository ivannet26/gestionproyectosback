from django.db import migrations


class MySQLRunSQL(migrations.RunSQL):
    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != "mysql":
            return
        super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != "mysql":
            return
        super().database_backwards(app_label, schema_editor, from_state, to_state)


IRREVERSIBLE_SQL = (
    "SIGNAL SQLSTATE '45000' "
    "SET MESSAGE_TEXT = 'Migracion irreversible: columnas heredadas de actividad eliminadas';"
)


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("proyectos", "0024_quick_tasks"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                MySQLRunSQL(
                    sql=[
                        "DROP TRIGGER IF EXISTS bi_actividad_estructura",
                        "DROP TRIGGER IF EXISTS bu_actividad_estructura",
                        "DROP TRIGGER IF EXISTS gm_au_programacion_historial",
                        "DROP TRIGGER IF EXISTS gm_bi_actividad_motivo",
                        "DROP TRIGGER IF EXISTS gm_bi_programacion",
                        "DROP TRIGGER IF EXISTS gm_bu_actividad_calendario",
                        "DROP TRIGGER IF EXISTS gm_bu_programacion",
                        "DROP PROCEDURE IF EXISTS gm_validar_dependencias_programacion",
                        "DROP PROCEDURE IF EXISTS sp_aplicar_estado_actividad",
                        "DROP PROCEDURE IF EXISTS sp_validar_estructura_actividad",
                        (
                            "ALTER TABLE actividad "
                            "DROP CHECK actividad_chk_2, "
                            "DROP CHECK actividad_chk_3, "
                            "DROP CHECK ck_actividad_precision"
                        ),
                        (
                            "ALTER TABLE actividad "
                            "DROP FOREIGN KEY fk_actividad_28, "
                            "DROP FOREIGN KEY fk_actividad_27"
                        ),
                        (
                            "ALTER TABLE actividad "
                            "DROP INDEX fk_actividad_28, "
                            "DROP INDEX uq_actividad_proyecto_fase_id"
                        ),
                        (
                            "CREATE OR REPLACE VIEW v_actividad_hoja AS "
                            "SELECT "
                            "a.id AS id, "
                            "a.proyecto_id AS proyecto_id, "
                            "a.padre_id AS padre_id, "
                            "a.nombre AS nombre, "
                            "a.descripcion AS descripcion, "
                            "a.responsable_id AS responsable_id, "
                            "a.estado_codigo AS estado_codigo, "
                            "a.prioridad AS prioridad, "
                            "a.fecha_inicio AS fecha_inicio, "
                            "a.fecha_fin AS fecha_fin, "
                            "a.duracion_estimada_minutos AS duracion_estimada_minutos, "
                            "a.avance AS avance, "
                            "a.creado_en AS creado_en, "
                            "a.actualizado_en AS actualizado_en "
                            "FROM actividad a "
                            "JOIN proyecto p ON p.id = a.proyecto_id AND p.archivado = 0 "
                            "WHERE NOT EXISTS (SELECT 1 FROM actividad h WHERE h.padre_id = a.id)"
                        ),
                        (
                            "CREATE OR REPLACE VIEW v_seguimiento_actividad AS "
                            "SELECT "
                            "a.id AS actividad_id, "
                            "a.proyecto_id AS proyecto_id, "
                            "a.padre_id AS padre_id, "
                            "a.nombre AS nombre, "
                            "a.responsable_id AS responsable_id, "
                            "CONCAT_WS(' ', t.nombres, t.apellidos) AS responsable, "
                            "a.estado_codigo AS estado_codigo, "
                            "a.prioridad AS prioridad, "
                            "a.fecha_inicio AS fecha_inicio, "
                            "a.fecha_fin AS fecha_fin, "
                            "a.avance AS avance, "
                            "CASE WHEN a.fecha_fin < CURDATE() AND e.terminal = 0 THEN 1 ELSE 0 END AS vencida, "
                            "CASE WHEN a.responsable_id IS NULL THEN 1 ELSE 0 END AS sin_responsable, "
                            "CASE WHEN NOT EXISTS (SELECT 1 FROM actividad h WHERE h.padre_id = a.id) THEN 1 ELSE 0 END AS es_hoja, "
                            "a.actualizado_en AS actualizado_en "
                            "FROM actividad a "
                            "JOIN proyecto p ON p.id = a.proyecto_id AND p.archivado = 0 "
                            "JOIN estado_actividad e ON e.codigo = a.estado_codigo "
                            "LEFT JOIN trabajador t ON t.id = a.responsable_id"
                        ),
                        (
                            "CREATE OR REPLACE VIEW v_avance_proyecto AS "
                            "SELECT "
                            "p.id AS proyecto_id, "
                            "p.codigo AS codigo, "
                            "p.nombre AS nombre, "
                            "p.estado_codigo AS estado_codigo, "
                            "COUNT(h.id) AS hojas_evaluables, "
                            "COALESCE(SUM(CASE WHEN h.estado_codigo = 'COMPLETADA' THEN 1 ELSE 0 END), 0) AS hojas_completadas, "
                            "ROUND(AVG(h.avance), 2) AS avance_porcentaje "
                            "FROM proyecto p "
                            "LEFT JOIN v_actividad_hoja h ON h.proyecto_id = p.id AND h.estado_codigo <> 'CANCELADA' "
                            "WHERE p.archivado = 0 "
                            "GROUP BY p.id, p.codigo, p.nombre, p.estado_codigo"
                        ),
                        (
                            "CREATE OR REPLACE VIEW v_avance_individual AS "
                            "SELECT "
                            "pm.proyecto_id AS proyecto_id, "
                            "pm.trabajador_id AS trabajador_id, "
                            "pm.activo AS miembro_activo, "
                            "COUNT(h.id) AS hojas_asignadas, "
                            "COALESCE(SUM(CASE WHEN h.estado_codigo = 'COMPLETADA' THEN 1 ELSE 0 END), 0) AS completadas, "
                            "COALESCE(SUM(CASE WHEN h.fecha_fin < CURDATE() AND h.estado_codigo <> 'COMPLETADA' THEN 1 ELSE 0 END), 0) AS vencidas, "
                            "ROUND(AVG(h.avance), 2) AS avance_porcentaje "
                            "FROM proyecto_miembro pm "
                            "LEFT JOIN v_actividad_hoja h ON h.proyecto_id = pm.proyecto_id AND h.responsable_id = pm.trabajador_id AND h.estado_codigo <> 'CANCELADA' "
                            "GROUP BY pm.proyecto_id, pm.trabajador_id, pm.activo"
                        ),
                        (
                            "ALTER TABLE actividad "
                            "DROP COLUMN fase_id, "
                            "DROP COLUMN calendario_revision, "
                            "DROP COLUMN precision_calendario, "
                            "DROP COLUMN hora_inicio_planificada, "
                            "DROP COLUMN hora_fin_planificada, "
                            "DROP COLUMN inicio_real_en, "
                            "DROP COLUMN fin_real_en, "
                            "DROP COLUMN motivo_cambio, "
                            "DROP COLUMN archivada"
                        ),
                    ],
                    reverse_sql=IRREVERSIBLE_SQL,
                ),
            ],
            state_operations=[],
        ),
    ]
