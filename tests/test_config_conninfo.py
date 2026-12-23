from psycopg.conninfo import conninfo_to_dict
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from apc.config import Settings

# Deliberately awkward test password; not a real credential.
AWKWARD = "p@ss w/rd:'x\\ host=evil%"  # pragma: allowlist secret


def settings():
    return Settings(
        postgres_password=SecretStr(AWKWARD),
        postgres_user="apc",
        postgres_host="db",
        postgres_port=5432,
        postgres_db="apc",
    )


def test_conninfo_quotes_values_so_they_cannot_add_parameters():
    parsed = conninfo_to_dict(settings().role_conninfo("apc_reader", SecretStr(AWKWARD)))
    assert parsed["password"] == AWKWARD
    assert parsed["host"] == "db" and parsed["user"] == "apc_reader"


def test_sqlalchemy_url_round_trips_the_password():
    url = make_url(settings().database_url)
    assert url.password == AWKWARD and url.host == "db" and url.database == "apc"
