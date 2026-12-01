from crawler import __version__
from crawler.main import main


def test_version_is_set():
    assert __version__


def test_main_without_command_prints_help(capsys):
    assert main([]) == 0
    assert "Crawler de veille" in capsys.readouterr().out
