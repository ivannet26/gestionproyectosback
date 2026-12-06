"""Generate DBA-reviewed SQL for orphaned triggers and views without executing DDL."""
from collections import defaultdict
from pathlib import Path
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import connection


HEADER_OWNER = re.compile(r"\bDEFINER\s*=\s*`(?:``|[^`])*`@`(?:``|[^`])*`", re.I)
DEPENDENCY_READS = {
    "proyecto": {"id"}, "actividad": {"id", "proyecto_id", "archivada"},
    "dependencia_actividad": {"proyecto_id", "predecesora_id", "sucesora_id"},
}
ALLOWED_READS = {
    "bi_fase_fecha": {"proyecto": {"id", "fecha_inicio", "fecha_fin"}},
    "bu_fase_fecha": {"proyecto": {"id", "fecha_inicio", "fecha_fin"},
                      "actividad": {"fase_id", "archivada", "fecha_inicio", "fecha_fin"}},
    "bu_proyecto_fecha": {"fase": {"proyecto_id", "archivada", "fecha_inicio", "fecha_fin"}},
    "gm_bi_dependencia_tipo": DEPENDENCY_READS,
    "gm_bu_dependencia_tipo": DEPENDENCY_READS,
}


def ident(name):
    return "`" + name.replace("`", "``") + "`"


def quote(value):
    if not re.fullmatch(r"[A-Za-z0-9_,]*", value):
        raise CommandError("Variable de sesión no reconocida. Revisa la definición.")
    return "'" + value + "'"


def ddl_block(kind, metadata, ddl, schema, name):
    replace = f"DROP TRIGGER IF EXISTS {schema}.{ident(name)}$$\n" if kind == "TRIGGER" else ""
    if kind == "VIEW":
        ddl = ddl.replace("CREATE ", "CREATE OR REPLACE ", 1)
    return (f"SET SESSION sql_mode={quote(metadata.get('sql_mode', ''))}$$\n"
            f"SET NAMES {quote(metadata['character_set_client'])} COLLATE {quote(metadata['collation_connection'])}$$\n"
            f"{replace}{ddl}$$\n")


class Command(BaseCommand):
    help = "Genera el inventario, los permisos y el SQL restaurable de los objetos sin propietario."

    def add_arguments(self, parser):
        parser.add_argument("directory", type=Path)
        parser.add_argument("--owner", default="gm_objetos", help="Nombre de una cuenta técnica nueva y bloqueada.")

    def handle(self, directory, owner, **options):
        if connection.vendor != "mysql":
            raise CommandError("Este plan requiere MySQL.")
        if directory.exists():
            raise CommandError("Elige una carpeta nueva para conservar el plan anterior.")
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,32}", owner):
            raise CommandError("Usa un nombre simple de hasta 32 caracteres para la cuenta técnica.")
        account = f"{ident(owner)}@`localhost`"
        reads = defaultdict(set)
        view_positions = {}
        restore, changes, grants, later, inventory = [], [], set(), set(), []
        with connection.cursor() as c:
            c.execute("SELECT DATABASE()")
            db = c.fetchone()[0]
            schema = ident(db)
            c.execute("SELECT 1 FROM mysql.user WHERE User=%s AND Host='localhost'", [owner])
            if c.fetchone():
                raise CommandError("La cuenta técnica ya existe. Revisa sus permisos y el inventario anterior.")
            for kind, catalog, scope, name_col in (
                ("VIEW", "VIEWS", "TABLE_SCHEMA", "TABLE_NAME"),
                ("TRIGGER", "TRIGGERS", "TRIGGER_SCHEMA", "TRIGGER_NAME"),
            ):
                c.execute(f"""SELECT o.{name_col},o.DEFINER FROM information_schema.{catalog} o
                    WHERE o.{scope}=DATABASE() AND NOT EXISTS (SELECT 1 FROM mysql.user u
                    WHERE CONCAT(u.User,'@',u.Host)=o.DEFINER) ORDER BY o.{name_col}""")
                for name, original_owner in c.fetchall():
                    c.execute(f"SHOW CREATE {kind} {ident(name)}")
                    meta = dict(zip((column[0] for column in c.description), c.fetchone()))
                    ddl = meta["Create View" if kind == "VIEW" else "SQL Original Statement"]
                    if not ddl or not HEADER_OWNER.search(ddl):
                        raise CommandError(f"No se pudo leer el propietario de {name}.")
                    if kind == "VIEW":
                        view_positions[name] = len(changes)
                        if "SQL SECURITY DEFINER" in ddl:
                            c.execute("""SELECT TABLE_SCHEMA,TABLE_NAME FROM information_schema.VIEW_TABLE_USAGE
                                WHERE VIEW_SCHEMA=DATABASE() AND VIEW_NAME=%s""", [name])
                            for ref_schema, table in c.fetchall():
                                if ref_schema != db:
                                    raise CommandError(f"Referencia fuera del esquema en {name}.")
                                aliases = re.findall(re.escape(ident(table)) + r"\s+`(\w+)`", ddl)
                                fields = {field for alias in aliases for field in
                                          re.findall(re.escape(ident(alias)) + r"\.`(\w+)`", ddl)}
                                if not fields:
                                    raise CommandError(f"Revisa las columnas de {table} usadas por {name}.")
                                reads[table].update(fields)
                            if name == "v_actividad_hoja":
                                reads["actividad"].update({"fase_id", "archivada"})
                                reads["fase"].update({"id", "proyecto_id", "archivada"})
                    else:
                        c.execute("""SELECT t.EVENT_OBJECT_TABLE,t.ACTION_STATEMENT,n.TRIGGER_NAME
                            FROM information_schema.TRIGGERS t LEFT JOIN information_schema.TRIGGERS n
                            ON n.TRIGGER_SCHEMA=t.TRIGGER_SCHEMA AND n.EVENT_OBJECT_TABLE=t.EVENT_OBJECT_TABLE
                            AND n.ACTION_TIMING=t.ACTION_TIMING AND n.EVENT_MANIPULATION=t.EVENT_MANIPULATION
                            AND n.ACTION_ORDER=t.ACTION_ORDER+1
                            WHERE t.TRIGGER_SCHEMA=DATABASE() AND t.TRIGGER_NAME=%s""", [name])
                        table, body, following = c.fetchone()
                        grants.add(f"GRANT TRIGGER ON {schema}.{ident(table)} TO {account};")
                        fields = sorted(set(re.findall(r"\b(?:NEW|OLD)\.`?(\w+)", body, re.I)))
                        if fields:
                            reads[table].update(fields)
                        updated = sorted(set(re.findall(r"\bSET\s+NEW\.`?(\w+)\s*=", body, re.I)))
                        if updated:
                            cols = ",".join(map(ident, updated))
                            grants.add(f"GRANT UPDATE ({cols}) ON {schema}.{ident(table)} TO {account};")
                        if re.search(r"\bCALL\s+sp_registrar_auditoria\s*\(", body, re.I):
                            later.add(f"GRANT EXECUTE ON PROCEDURE {schema}.`sp_registrar_auditoria` TO {account};")
                        elif not (name in ALLOWED_READS or re.fullmatch(
                                r"\s*(?:BEGIN\s+)?SIGNAL\s+SQLSTATE\s+'45000'\s+SET\s+MESSAGE_TEXT\s*=\s*'[^']*'\s*;?(?:\s*END)?\s*", body, re.I)):
                            raise CommandError(f"Revisa los privilegios del cuerpo de {name}.")
                        for table_read, columns in ALLOWED_READS.get(name, {}).items():
                            reads[table_read].update(columns)
                        if following:
                            ddl = ddl.replace("FOR EACH ROW", f"FOR EACH ROW PRECEDES {ident(following)}", 1)
                    inventory.append(f"{kind}\t{name}\t{original_owner}")
                    restore.append(ddl_block(kind, meta, ddl, schema, name))
                    changed = HEADER_OWNER.sub(lambda _: "DEFINER="+account, ddl, count=1)
                    changes.append(ddl_block(kind, meta, changed, schema, name))
            for table, required in reads.items():
                c.execute("""SELECT COLUMN_NAME FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s""", [table])
                present = {row[0] for row in c.fetchall()}
                missing = required - present
                if missing and (table != "actividad" or missing - {"fase_id", "archivada"}):
                    raise CommandError(f"Revisa las columnas ausentes de {table}.")
                for script, fields in ((grants, required & present), (later, missing)):
                    if fields:
                        cols = ",".join(ident(field) for field in sorted(fields))
                        grant = f"GRANT SELECT ({cols}) ON {schema}.{ident(table)} TO {account}"
                        if table in view_positions:
                            # MySQL checks the view owner when granting access to its columns.
                            changes[view_positions[table]] += grant + "$$\n"
                        else:
                            script.add(grant + ";")
        if not inventory:
            self.stdout.write("No hay triggers ni vistas con DEFINER inexistente.")
            return
        directory.mkdir(parents=True)
        header = f"USE {schema};\nDELIMITER $$\n"
        scripts = {
            "inventario.tsv": "\n".join(inventory),
            "1-permisos.sql": f"CREATE USER {account} ACCOUNT LOCK;\n" + "\n".join(sorted(grants)),
            "2-propietarios.sql": header + "\n".join(changes) + "DELIMITER ;",
            "3-permisos-rutina.sql": "\n".join(sorted(later)),
            "respaldo-definiciones.sql": header + "\n".join(restore) + "DELIMITER ;",
        }
        for filename, content in scripts.items():
            (directory / filename).write_text(content+"\n", encoding="utf8", newline="\n")
        self.stdout.write(f"{len(inventory)} objetos inventariados. Revisa el SQL en {directory}.")
