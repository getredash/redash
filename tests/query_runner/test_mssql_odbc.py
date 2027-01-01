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
