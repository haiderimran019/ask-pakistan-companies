import pytest

from apc import __version__
from apc.cli import main


def test_main_without_args_succeeds():
    assert main([]) == 0


def test_version_flag_prints_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out
