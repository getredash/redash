from redash.query_runner.mssql_odbc import build_connection_string, server_with_port


def test_server_with_port_appends_non_default_port():
    # Microsoft's ODBC driver ignores a separate Port= keyword, so the
    # configured port must be appended to the server name.
    assert server_with_port("sqlserver.domain.com", 51563) == "sqlserver.domain.com,51563"


def test_server_with_port_appends_default_port():
    assert server_with_port("sqlserver.domain.com", 1433) == "sqlserver.domain.com,1433"


def test_server_with_port_keeps_existing_port():
    # Entering "host,port" in the server field was the previous
    # workaround; it must not gain a second port.
    assert server_with_port("sqlserver.domain.com,51563", 1433) == "sqlserver.domain.com,51563"


def test_server_with_port_supports_named_instance():
    assert server_with_port(r"sqlserver.domain.com\SQLEXPRESS", 51563) == r"sqlserver.domain.com\SQLEXPRESS,51563"


def test_server_with_port_keeps_existing_port_in_braces():
    # ODBC values may be brace-quoted; "{host,port}" already carries a
    # port and must not gain a second one after the closing brace.
    assert server_with_port("{sqlserver.domain.com,51563}", 1433) == "{sqlserver.domain.com,51563}"


def test_server_with_port_appends_inside_braces():
    assert server_with_port("{sqlserver.domain.com}", 51563) == "{sqlserver.domain.com,51563}"


def test_server_with_port_named_instance_default_port_preserves_discovery():
    # Appending the default port to a named instance would bypass SQL
    # Server Browser discovery of the instance's actual (dynamic) port.
    # The schema default of 1433 must not be forced onto it; an explicit
    # non-default port still is (see test above).
    assert server_with_port(r"sqlserver.domain.com\SQLEXPRESS", 1433) == r"sqlserver.domain.com\SQLEXPRESS"


def test_server_with_port_rejects_fractional_port():
    # The schema declares port as "number", so 51563.5 can arrive; it must
    # be rejected rather than silently truncated to 51563.
    assert server_with_port("sqlserver.domain.com", 51563.5) == "sqlserver.domain.com"
    assert server_with_port("sqlserver.domain.com", "51563.5") == "sqlserver.domain.com"
    assert server_with_port("sqlserver.domain.com", 51563.0) == "sqlserver.domain.com,51563"


def test_server_with_port_handles_missing_values():
    assert server_with_port("sqlserver.domain.com", None) == "sqlserver.domain.com"
    assert server_with_port(None, 51563) is None
    assert server_with_port("sqlserver.domain.com", "invalid") == "sqlserver.domain.com"


def test_build_connection_string_embeds_port_in_server():
    connection_string = build_connection_string(
        {
            "server": "sqlserver.domain.com",
            "port": 51563,
            "user": "user",
            "password": "password",
            "db": "database",
        }
    )

    assert "Server=sqlserver.domain.com,51563" in connection_string
    assert "Port=" not in connection_string
    assert "Database=database" in connection_string
    assert "Encrypt=NO" in connection_string


def test_build_connection_string_defaults_to_port_1433():
    connection_string = build_connection_string(
        {
            "server": "sqlserver.domain.com",
            "user": "user",
            "password": "password",
            "db": "database",
        }
    )

    assert "Server=sqlserver.domain.com,1433" in connection_string


def test_build_connection_string_named_instance_without_port():
    # No configured port: do not force the 1433 default onto a named
    # instance, so instance discovery keeps working.
    connection_string = build_connection_string(
        {
            "server": r"sqlserver.domain.com\SQLEXPRESS",
            "user": "user",
            "password": "password",
            "db": "database",
        }
    )

    assert r"Server=sqlserver.domain.com\SQLEXPRESS;" in connection_string
    assert ",1433" not in connection_string


def test_build_connection_string_ssl_options():
    base = {
        "server": "sqlserver.domain.com",
        "port": 51563,
        "user": "user",
        "password": "password",
        "db": "database",
        "use_ssl": True,
    }

    unverified = build_connection_string(base)
    assert "Encrypt=YES" in unverified
    assert "TrustServerCertificate=YES" in unverified

    verified = build_connection_string({**base, "verify_ssl": True})
    assert "Encrypt=YES" in verified
    assert "TrustServerCertificate=NO" in verified
