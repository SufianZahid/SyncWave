"""The command line, driven with typed commands against a real server."""

import pytest

from client.cli import CommandLine
from tests.conftest import PASSWORD


@pytest.fixture
def cli(net, monkeypatch):
    monkeypatch.setattr("getpass.getpass", lambda prompt: PASSWORD)
    line = CommandLine(net.client().config)
    yield line
    line.client.close()


def test_session(net, cli, capsys, tmp_path):
    sara = net.user("sara")
    for command in ("/register Ali", "/login ali", "/msg sara hello there",
                    "/group create lab", "/history sara", "/online"):
        cli.execute(command)
    assert sara.wait_for("message")["body"] == "hello there"
    path = tmp_path / "my file.txt"
    path.write_text("data")
    cli.execute(f'/send sara "{path}"')
    assert sara.wait_for("file_received")["name"] == "my file.txt"
    output = capsys.readouterr().out
    assert "Logged in as ali" in output
    assert "ali: hello there" in output
    assert "#lab members: ali" in output


@pytest.mark.parametrize("command, expected", [
    ("/nope", "unknown command"),
    ("hello", "unknown command"),
    ("/msg", "Usage"),
    ("/msg sara", "Usage"),
    ("/group send", "Usage"),
    ("/history sara many", "Usage"),
    ("/msg sara hi", "not connected"),
    ("/send sara missing.txt", "missing.txt"),
    ("/p2p #lab x", "Usage"),
    ("/register a b", "400"),
])
def test_mistakes_are_explained(cli, capsys, command, expected):
    cli.execute(command)
    assert expected in capsys.readouterr().out
