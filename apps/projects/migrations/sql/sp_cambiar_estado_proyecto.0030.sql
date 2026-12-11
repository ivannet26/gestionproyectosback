CREATE PROCEDURE `sp_cambiar_estado_proyecto`(IN p_proyecto BIGINT UNSIGNED,
 IN p_destino VARCHAR(20),IN p_motivo VARCHAR(500))
SQL SECURITY INVOKER
BEGIN
 DECLARE v_origen VARCHAR(20) DEFAULT NULL;
 DECLARE v_motivo BOOLEAN;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
 START TRANSACTION;
 SELECT estado_codigo INTO v_origen FROM proyecto WHERE id=p_proyecto AND archivado=0 FOR UPDATE;
 IF v_origen IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Proyecto inexistente o archivado.'; END IF;
 CALL sp_validar_supervisor(p_proyecto);
 IF NOT EXISTS(SELECT 1 FROM transicion_proyecto WHERE origen=v_origen AND destino=p_destino) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Transicion de proyecto no permitida.';
 END IF;
 SELECT requiere_motivo INTO v_motivo FROM transicion_proyecto WHERE origen=v_origen AND destino=p_destino;
 IF v_motivo=1 AND (p_motivo IS NULL OR CHAR_LENGTH(TRIM(p_motivo))=0) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Debe indicar el motivo del cambio de proyecto.';
 END IF;
 IF p_destino='EN_CURSO' AND NOT EXISTS(SELECT 1 FROM proyecto_miembro pm JOIN trabajador t ON t.id=pm.trabajador_id AND t.activo=1
 WHERE pm.proyecto_id=p_proyecto AND pm.activo=1 AND pm.rol_proyecto='RESPONSABLE') THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='El proyecto requiere un responsable activo.';
 END IF;
 IF p_destino='CANCELADO' AND EXISTS(SELECT 1 FROM actividad
 WHERE proyecto_id=p_proyecto AND archivada=0 AND estado_codigo NOT IN ('COMPLETADA','CANCELADA')) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='El proyecto conserva actividades abiertas.';
 END IF;
 IF p_destino='FINALIZADO' THEN
  IF EXISTS(
   SELECT 1 FROM actividad a
   LEFT JOIN proyecto_estado_actividad s ON s.proyecto_id=a.proyecto_id AND s.estado_codigo=a.estado_codigo
   LEFT JOIN estado_actividad_definicion d ON d.proyecto_id=a.proyecto_id AND d.estado_codigo=a.estado_codigo
   LEFT JOIN estado_actividad e ON e.codigo=a.estado_codigo
   WHERE a.proyecto_id=p_proyecto AND a.archivada=0
   AND COALESCE(s.categoria,d.categoria,IF(e.terminal=1,'closed','active'))<>'closed'
  ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Todas las tareas y subtareas vigentes deben pertenecer a Cerrado.'; END IF;
  IF NOT EXISTS(SELECT 1 FROM v_actividad_hoja WHERE proyecto_id=p_proyecto AND estado_codigo<>'CANCELADA') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='El proyecto no tiene trabajo completado para justificar su finalizacion.';
  END IF;
  IF EXISTS(SELECT 1 FROM v_estado_entregable WHERE proyecto_id=p_proyecto AND obligatorio=1 AND estado_revision<>'APROBADO') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Hay entregables obligatorios sin aprobar en su ultima version.';
  END IF;
 END IF;
 IF v_origen IN ('FINALIZADO','CANCELADO') AND EXISTS(SELECT 1 FROM asignacion_proyecto
 WHERE proyecto_id=p_proyecto AND anulada=0 AND fecha_fin>=CURDATE()) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Anule o reprograme las reservas futuras antes de reabrir el proyecto.';
 END IF;
 UPDATE proyecto SET estado_codigo=p_destino,motivo_cambio=p_motivo,actualizado_en=UTC_TIMESTAMP(6) WHERE id=p_proyecto;
 COMMIT;
END
