import logging
import re

from redash.query_runner import (
    BaseSQLQueryRunner,
    JobTimeoutException,
    register,
)
from redash.query_runner.mssql import types_map

logger = logging.getLogger(__name__)

try:
    import pyodbc

    enabled = True
except ImportError:
    enabled = False


def server_with_port(server, port):
    """Return the ODBC ``Server`` value with the port appended.

    Microsoft's ODBC Driver for SQL Server has no separate ``Port``
    connection-string keyword; the port must be appended to the server
    name after a comma (``Server=host,51563``). A ``Port=`` keyword is
    silently ignored, so connections to non-default ports fail.

    Servers that already carry a port (the previous workaround of
    entering ``host,port`` in the server field, optionally brace-quoted
    as ``{host,port}``) are left unchanged.

    A named instance (``host\\INSTANCE``) with the default port is also
    left unchanged: appending ``,1433`` would bypass SQL Server Browser
    discovery of the instance's actual port, which is how such
    configurations connected when ``Port=`` was still being ignored.
    An explicitly configured non-default port is appended as usual.
    """
    if not server or not port:
        return server

    if re.search(r",\s*\d+\s*}?\s*$", server):
        return server

    if isinstance(port, bool) or (isinstance(port, float) and not port.is_integer()):
        return server

    try:
        port = int(port)
    except (TypeError, ValueError):
        return server

    if port == 1433 and "\\" in server:
        return server

    stripped = server.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        return stripped[:-1].rstrip() + ",{}".format(port) + "}"

    return "{},{}".format(server, port)


def build_connection_string(configuration):
    connection_params = {
        "Driver": "{ODBC Driver 18 for SQL Server}",
        "Server": server_with_port(configuration.get("server"), configuration.get("port", 1433)),
        "Database": configuration["db"],
        "Uid": configuration.get("user", ""),
        "Pwd": configuration.get("password", ""),
    }

    if configuration.get("use_ssl", False):
        connection_params["Encrypt"] = "YES"
        connection_params["TrustServerCertificate"] = "NO" if configuration.get("verify_ssl") else "YES"
    else:
        connection_params["Encrypt"] = "NO"

    return ";".join("{}={}".format(key, value) for key, value in connection_params.items())


class SQLServerODBC(BaseSQLQueryRunner):
    should_annotate_query = False
    noop_query = "SELECT 1"

    limit_query = " TOP 1000"
    limit_keywords = ["TOP"]
    limit_after_select = True

    @classmethod
    def configuration_schema(cls):
        return {
            "type": "object",
            "properties": {
                "server": {"type": "string"},
                "port": {"type": "number", "default": 1433},
                "user": {"type": "string"},
                "password": {"type": "string"},
                "db": {"type": "string", "title": "Database Name"},
                "charset": {
                    "type": "string",
                    "default": "UTF-8",
                    "title": "Character Set",
                },
                "use_ssl": {
                    "type": "boolean",
                    "title": "Use SSL",
                    "default": False,
                },
                "verify_ssl": {
                    "type": "boolean",
                    "title": "Verify SSL certificate",
                    "default": False,
                },
            },
            "order": [
                "server",
                "port",
                "user",
                "password",
                "db",
                "charset",
                "use_ssl",
                "verify_ssl",
            ],
            "required": ["server", "user", "password", "db"],
            "secret": ["password"],
            "extra_options": ["verify_ssl", "use_ssl"],
        }

    @classmethod
    def enabled(cls):
        return enabled

    @classmethod
    def name(cls):
        return "Microsoft SQL Server (ODBC)"

    @classmethod
    def type(cls):
        return "mssql_odbc"

    @property
    def supports_auto_limit(self):
        return False

    def _get_tables(self, schema):
        query = """
        SELECT table_schema, table_name, column_name
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE table_schema NOT IN ('guest','INFORMATION_SCHEMA','sys','db_owner','db_accessadmin'
                                  ,'db_securityadmin','db_ddladmin','db_backupoperator','db_datareader'
                                  ,'db_datawriter','db_denydatareader','db_denydatawriter'
                                  );
        """

        results, error = self.run_query(query, None)

        if error is not None:
            self._handle_run_query_error(error)

        for row in results["rows"]:
            if row["table_schema"] != self.configuration["db"]:
                table_name = "{}.{}".format(row["table_schema"], row["table_name"])
            else:
                table_name = row["table_name"]

            if table_name not in schema:
                schema[table_name] = {"name": table_name, "columns": []}

            schema[table_name]["columns"].append(row["column_name"])

        return list(schema.values())

    def run_query(self, query, user):
        connection = None

        try:
            connection_string = build_connection_string(self.configuration)

            connection = pyodbc.connect(connection_string)
            cursor = connection.cursor()
            logger.debug("SQLServerODBC running query: %s", query)
            cursor.execute(query)
            data = cursor.fetchall()

            if cursor.description is not None:
                columns = self.fetch_columns([(i[0], types_map.get(i[1], None)) for i in cursor.description])
                rows = [dict(zip((column["name"] for column in columns), row)) for row in data]

                data = {"columns": columns, "rows": rows}
                error = None
            else:
                error = "No data was returned."
                data = None

            cursor.close()
        except pyodbc.Error as e:
            try:
                # Query errors are at `args[1]`
                error = e.args[1]
            except IndexError:
                # Connection errors are `args[0][1]`
                error = e.args[0][1]
            data = None
        except (KeyboardInterrupt, JobTimeoutException):
            connection.cancel()
            raise
        finally:
            if connection:
                connection.close()

        return data, error


register(SQLServerODBC)
