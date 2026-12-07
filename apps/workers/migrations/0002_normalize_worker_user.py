from django.contrib.auth.hashers import make_password
from django.db import migrations


TRIGGER_SQL = """
CREATE TRIGGER gm_au_actividad_historial AFTER UPDATE ON actividad FOR EACH ROW
BEGIN
 DECLARE v_autor VARCHAR(225);
 DECLARE v_operacion CHAR(36);
 DECLARE v_anterior JSON;
 DECLARE v_nuevo JSON;
 IF @gm_usuario_id IS NOT NULL THEN
  SELECT CONCAT(w.nombres, ' ', w.apellidos) INTO v_autor
  FROM trabajador w
  WHERE w.id = @gm_usuario_id AND w.activo = 1;
  IF v_autor IS NULL THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Autor de actividad no disponible';
  END IF;
  SET v_operacion = COALESCE(@gm_operacion_id, UUID());
  IF NOT(OLD.nombre <=> NEW.nombre) THEN
   INSERT INTO actividad_historial(proyecto_id, actividad_id, operacion_id, autor_id, autor_nombre, accion, campo, valor_anterior, valor_nuevo, creado_en)
   VALUES(NEW.proyecto_id, NEW.id, v_operacion, @gm_usuario_id, v_autor, 'changed', 'name', JSON_EXTRACT(JSON_OBJECT('v', OLD.nombre), '$.v'), JSON_EXTRACT(JSON_OBJECT('v', NEW.nombre), '$.v'), UTC_TIMESTAMP(6));
  END IF;
  IF NOT(OLD.prioridad <=> NEW.prioridad) THEN
   INSERT INTO actividad_historial(proyecto_id, actividad_id, operacion_id, autor_id, autor_nombre, accion, campo, valor_anterior, valor_nuevo, creado_en)
   VALUES(NEW.proyecto_id, NEW.id, v_operacion, @gm_usuario_id, v_autor, 'changed', 'priority', JSON_EXTRACT(JSON_OBJECT('v', OLD.prioridad), '$.v'), JSON_EXTRACT(JSON_OBJECT('v', NEW.prioridad), '$.v'), UTC_TIMESTAMP(6));
  END IF;
  IF NOT(OLD.fecha_inicio <=> NEW.fecha_inicio) THEN
   INSERT INTO actividad_historial(proyecto_id, actividad_id, operacion_id, autor_id, autor_nombre, accion, campo, valor_anterior, valor_nuevo, creado_en)
   VALUES(NEW.proyecto_id, NEW.id, v_operacion, @gm_usuario_id, v_autor, 'changed', 'start_date', JSON_EXTRACT(JSON_OBJECT('v', OLD.fecha_inicio), '$.v'), JSON_EXTRACT(JSON_OBJECT('v', NEW.fecha_inicio), '$.v'), UTC_TIMESTAMP(6));
  END IF;
  IF NOT(OLD.fecha_fin <=> NEW.fecha_fin) THEN
   INSERT INTO actividad_historial(proyecto_id, actividad_id, operacion_id, autor_id, autor_nombre, accion, campo, valor_anterior, valor_nuevo, creado_en)
   VALUES(NEW.proyecto_id, NEW.id, v_operacion, @gm_usuario_id, v_autor, 'changed', 'due_date', JSON_EXTRACT(JSON_OBJECT('v', OLD.fecha_fin), '$.v'), JSON_EXTRACT(JSON_OBJECT('v', NEW.fecha_fin), '$.v'), UTC_TIMESTAMP(6));
  END IF;
  IF NOT(OLD.duracion_estimada_minutos <=> NEW.duracion_estimada_minutos) THEN
   INSERT INTO actividad_historial(proyecto_id, actividad_id, operacion_id, autor_id, autor_nombre, accion, campo, valor_anterior, valor_nuevo, creado_en)
   VALUES(NEW.proyecto_id, NEW.id, v_operacion, @gm_usuario_id, v_autor, 'changed', 'estimated_minutes', JSON_EXTRACT(JSON_OBJECT('v', OLD.duracion_estimada_minutos), '$.v'), JSON_EXTRACT(JSON_OBJECT('v', NEW.duracion_estimada_minutos), '$.v'), UTC_TIMESTAMP(6));
  END IF;
  IF NOT(OLD.estado_codigo <=> NEW.estado_codigo) THEN
   SET v_anterior = COALESCE(
    JSON_EXTRACT(CONVERT(@gm_estados_anteriores USING utf8mb4), CONCAT('$."', OLD.estado_codigo, '"')),
    (SELECT JSON_OBJECT('code', estado_codigo, 'name', nombre, 'category', categoria, 'tema_id', tema_id) FROM proyecto_estado_actividad WHERE proyecto_id = OLD.proyecto_id AND estado_codigo = OLD.estado_codigo),
    JSON_OBJECT('code', OLD.estado_codigo, 'name', (SELECT nombre FROM estado_actividad WHERE codigo = OLD.estado_codigo))
   );
   SET v_nuevo = COALESCE(
    (SELECT JSON_OBJECT('code', estado_codigo, 'name', nombre, 'category', categoria, 'tema_id', tema_id) FROM proyecto_estado_actividad WHERE proyecto_id = NEW.proyecto_id AND estado_codigo = NEW.estado_codigo),
    JSON_OBJECT('code', NEW.estado_codigo, 'name', (SELECT nombre FROM estado_actividad WHERE codigo = NEW.estado_codigo))
   );
   INSERT INTO actividad_historial(proyecto_id, actividad_id, operacion_id, autor_id, autor_nombre, accion, campo, valor_anterior, valor_nuevo, creado_en)
   VALUES(NEW.proyecto_id, NEW.id, v_operacion, @gm_usuario_id, v_autor, 'changed', 'state_code', v_anterior, v_nuevo, UTC_TIMESTAMP(6));
  END IF;
 END IF;
END
"""


PROCEDURE_SQL = """
CREATE PROCEDURE sp_registrar_auditoria(
 IN p_proyecto BIGINT UNSIGNED,
 IN p_entidad VARCHAR(50),
 IN p_clave VARCHAR(160),
 IN p_accion VARCHAR(6),
 IN p_anterior JSON,
 IN p_nuevo JSON
)
BEGIN
 IF @gm_usuario_id IS NULL OR NOT EXISTS(SELECT 1 FROM trabajador WHERE id = @gm_usuario_id AND activo = 1) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Establezca @gm_usuario_id con una cuenta activa autenticada.';
 END IF;
 INSERT INTO auditoria_evento(proyecto_id, entidad, clave, accion, usuario_id, cuenta_bd, anterior, nuevo)
 VALUES(p_proyecto, p_entidad, p_clave, p_accion, @gm_usuario_id, USER(), p_anterior, p_nuevo);
END
"""


def normalize_worker_user(apps, schema_editor):
    if schema_editor.connection.vendor != "mysql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            "ALTER TABLE trabajador "
            "ADD COLUMN password_hash VARCHAR(255) NULL, "
            "ADD COLUMN rol VARCHAR(24) NOT NULL DEFAULT 'TRABAJADOR', "
            "ADD COLUMN creado_en DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()), "
            "ADD COLUMN actualizado_en DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP())"
        )
        cursor.execute(
            "UPDATE trabajador t "
            "JOIN usuario u ON u.trabajador_id = t.id "
            "LEFT JOIN usuario_rol ur ON ur.usuario_id = u.id "
            "SET "
            "t.password_hash = u.password_hash, "
            "t.rol = COALESCE(ur.rol_codigo, 'TRABAJADOR'), "
            "t.activo = (u.activo AND t.activo), "
            "t.creado_en = DATE_FORMAT(u.creado_en, '%Y-%m-%d %H:%i:%s'), "
            "t.actualizado_en = DATE_FORMAT(u.creado_en, '%Y-%m-%d %H:%i:%s')"
        )
        cursor.execute(
            "UPDATE trabajador SET password_hash = %s WHERE password_hash IS NULL",
            [make_password(None)],
        )
        cursor.execute(
            "ALTER TABLE trabajador "
            "MODIFY password_hash VARCHAR(255) NOT NULL, "
            "ADD CONSTRAINT ck_trabajador_rol CHECK (rol IN ('ADMINISTRADOR', 'TRABAJADOR'))"
        )
        for table, column in [
            ("auditoria_evento", "usuario_id"),
            ("comentario_actividad", "autor_id"),
            ("entregable_version", "subido_por"),
            ("revision_entregable", "revisor_id"),
            ("auth_token", "user_id"),
            ("auth_recovery_request", "user_id"),
            ("auth_recovery_request", "resolved_by_id"),
            ("auth_invitation", "user_id"),
            ("auth_invitation", "created_by_id"),
            ("proyecto_favorito", "usuario_id"),
            ("actividad_calendario_intento", "actor_id"),
            ("proyectos_taskfavorite", "user_id"),
            ("proyectos_quicktaskoperation", "user_id"),
        ]:
            cursor.execute(
                f"UPDATE {table} r JOIN usuario u ON u.id = r.{column} "
                f"SET r.{column} = u.trabajador_id WHERE u.id <> u.trabajador_id"
            )
        cursor.execute("ALTER TABLE auditoria_evento DROP FOREIGN KEY fk_auditoria_evento_44")
        cursor.execute("ALTER TABLE comentario_actividad DROP FOREIGN KEY fk_comentario_actividad_42")
        cursor.execute("ALTER TABLE entregable_version DROP FOREIGN KEY fk_entregable_version_38")
        cursor.execute("ALTER TABLE revision_entregable DROP FOREIGN KEY fk_revision_entregable_40")
        cursor.execute(
            "ALTER TABLE auditoria_evento ADD CONSTRAINT fk_auditoria_evento_44 "
            "FOREIGN KEY (usuario_id) REFERENCES trabajador (id)"
        )
        cursor.execute(
            "ALTER TABLE comentario_actividad ADD CONSTRAINT fk_comentario_actividad_42 "
            "FOREIGN KEY (autor_id) REFERENCES trabajador (id)"
        )
        cursor.execute(
            "ALTER TABLE entregable_version ADD CONSTRAINT fk_entregable_version_38 "
            "FOREIGN KEY (subido_por) REFERENCES trabajador (id)"
        )
        cursor.execute(
            "ALTER TABLE revision_entregable ADD CONSTRAINT fk_revision_entregable_40 "
            "FOREIGN KEY (revisor_id) REFERENCES trabajador (id)"
        )
        cursor.execute("DROP TRIGGER IF EXISTS gm_au_actividad_historial")
        cursor.execute(TRIGGER_SQL)
        cursor.execute("DROP PROCEDURE IF EXISTS sp_registrar_auditoria")
        cursor.execute(PROCEDURE_SQL)
        cursor.execute("DROP TABLE IF EXISTS usuario_rol")
        cursor.execute("DROP TABLE IF EXISTS usuario")
        cursor.execute("DROP TABLE IF EXISTS rol")


def fail_reverse(apps, schema_editor):
    raise RuntimeError("Migracion irreversible: usuario, usuario_rol y rol fueron consolidadas en trabajador")


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("workers", "0001_existing_worker_models"),
        ("autenticacion", "0007_worker_area_ownership"),
    ]

    operations = [
        migrations.RunPython(normalize_worker_user, fail_reverse),
    ]
