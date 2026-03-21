import pytest
import os
from git_nudge.main import validate_config


def test_validate_config_exits_on_missing_env(mocker):
    # Czyścimy środowisko przed testem
    mocker.patch.dict(os.environ, {}, clear=True)

    # Przechwytujemy sys.exit
    with pytest.raises(SystemExit) as excinfo:
        validate_config()

    # Sprawdzamy, czy wyjście było z kodem błędu 1
    assert excinfo.value.code == 1


def test_validate_config_passes_on_full_env(mocker):
    # Ustawiamy wszystkie wymagane zmienne
    mocker.patch.dict(
        os.environ,
        {
            "GITLAB_TOKEN": "token",
            "GITLAB_PROJECT_ID": "123",
            "SLACK_WEBHOOK_URL": "http://slack",
        },
        clear=True,
    )

    # To nie powinno rzucić żadnym błędem ani wyjściem
    validate_config()
