"""ELI-104: the one-off aiFind migration runs from the command line.

The owner retires aiFind after one final copy and does not want a saved
integration under Einstellungen. `scripts/ats_import.py` is that one-off path,
and it must (a) say WHICH aiFind instance to read (realm + host, which the
connector refuses to guess) and (b) bring the files too, not only the records.
"""

from __future__ import annotations

import uuid

import pytest

from scripts import ats_import


def test_credentials_carry_the_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_FIND_EMAIL", "someone@example.com")
    monkeypatch.setenv("AI_FIND_PWD", "pw")
    creds = ats_import._credentials(realm="panam", host="panam.apps.aifind.de")
    assert creds.username == "someone@example.com"
    assert creds.config == {"realm": "panam", "host": "panam.apps.aifind.de"}


def test_instance_falls_back_to_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ELIGO_ATS_REALM", "muster")
    monkeypatch.setenv("ELIGO_ATS_HOST", "muster.apps.aifind.de")
    creds = ats_import._credentials(realm=None, host=None)
    assert creds.config == {"realm": "muster", "host": "muster.apps.aifind.de"}


def test_the_cli_offers_the_one_off_switches() -> None:
    parser = ats_import.build_parser()
    args = parser.parse_args(
        ["--workspace", "Panam", "--realm", "panam", "--host", "panam.apps.aifind.de",
         "--read-cvs", "--max-mb", "1500"]
    )
    assert args.workspace == "Panam"
    assert args.read_cvs is True
    assert args.max_mb == 1500
    assert args.tenant is None


def test_a_workspace_is_named_or_given_by_id() -> None:
    parser = ats_import.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--realm", "x"])  # neither --tenant nor --workspace
    tid = str(uuid.uuid4())
    assert parser.parse_args(["--tenant", tid]).tenant == tid
