CREATE PROCEDURE `sp_registrar_auditoria`(IN p_proyecto BIGINT UNSIGNED,IN p_entidad VARCHAR(50),
 IN p_clave VARCHAR(160),IN p_accion VARCHAR(6),IN p_anterior JSON,IN p_nuevo JSON)
BEGIN
 IF @gm_usuario_id IS NULL OR NOT EXISTS(SELECT 1 FROM usuario WHERE id=@gm_usuario_id AND activo=1) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Establezca @gm_usuario_id con una cuenta activa autenticada.';
 END IF;
 INSERT INTO auditoria_evento(proyecto_id,entidad,clave,accion,usuario_id,cuenta_bd,anterior,nuevo)
 VALUES(p_proyecto,p_entidad,p_clave,p_accion,@gm_usuario_id,USER(),p_anterior,p_nuevo);
END
