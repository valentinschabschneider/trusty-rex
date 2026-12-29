import re
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_migrate_logbook_only_calls_generated_methods(client):
    """The names of the client methods come from the names of the route functions."""
    template = ROOT / "api-clients/typescript-fetch/templates/migrateLogbook.mustache"
    called = set(re.findall(r"\bapi\.(\w+)\(", template.read_text()))
    generated = {
        re.sub(r"_+(\w)", lambda match: match[1].upper(), operation["operationId"].strip("_"))
        for methods in client.app.openapi()["paths"].values()
        for operation in methods.values()
    }

    assert len(called) == 2
    assert called <= generated
