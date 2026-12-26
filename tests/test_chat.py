"""Functional tests: accounts, messages, groups, history, presence."""

import pytest

from common.errors import ProtocolError
from tests.conftest import PASSWORD


def error_code(action, *args):
    with pytest.raises(ProtocolError) as caught:
        action(*args)
    return caught.value.code


def test_wrong_password_unknown_user_and_taken_name(net):
    net.user("ali")
    other = net.client()
    assert error_code(other.login, "ali", "wrong password") == 401
    assert error_code(other.login, "nobody", PASSWORD) == 401
    assert error_code(other.register, "ali", PASSWORD) == 409
    assert error_code(other.send_message, "ali", "hi") == 401  # not logged in


def test_login_is_blocked_after_five_failures(net):
    net.user("ali")
    other = net.client()
    codes = [error_code(other.login, "ali", "wrong password") for _ in range(6)]
    assert codes == [401] * 5 + [429]
    assert error_code(other.login, "ali", PASSWORD) == 429


def test_private_message_is_delivered_and_acknowledged(net):
    ali, sara = net.user("ali"), net.user("sara")
    msg_id = ali.send_message("sara", "salam سلام 👋")
    received = sara.wait_for("message")
    assert (received["from"], received["body"]) == ("ali", "salam سلام 👋")
    assert ali.wait_for("delivered")["msg_id"] == msg_id
    assert error_code(ali.send_message, "nobody", "hi") == 404


def test_offline_messages_arrive_once_after_login(net):
    ali, sara = net.user("ali"), net.user("sara")
    sara.close()
    net.wait_until_gone("sara")
    ids = [ali.send_message("sara", f"message {n}") for n in range(3)]

    sara = net.user("sara", new=False)
    assert sara.wait_for("sync")["messages"] == 3
    for msg_id in ids:
        ali.wait_for("delivered", lambda d: d["msg_id"] == msg_id)
    assert [d["body"] for k, d in sara.events if k == "message"] == [
        "message 0", "message 1", "message 2"]

    sara.close()
    net.wait_until_gone("sara")
    assert net.user("sara", new=False).wait_for("sync")["messages"] == 0


def test_group_messages_reach_members_only(net):
    ali, sara, omar = net.user("ali"), net.user("sara"), net.user("omar")
    ali.group("create", "cn_lab")
    assert sara.group("join", "cn_lab") == ["ali", "sara"]
    ali.send_message("#cn_lab", "hello group")
    assert sara.wait_for("message")["to"] == "#cn_lab"

    assert error_code(omar.send_message, "#cn_lab", "let me in") == 403
    assert error_code(omar.history, "#cn_lab") == 403
    assert error_code(omar.group, "create", "cn_lab") == 409
    assert error_code(omar.group, "join", "missing") == 404
    assert sara.group("leave", "cn_lab") == ["ali"]
    assert error_code(sara.send_message, "#cn_lab", "bye") == 403
    assert omar.count("message") == ali.count("message") == 0


def test_history_pages_and_privacy(net):
    ali, sara, omar = net.user("ali"), net.user("sara"), net.user("omar")
    for number in range(5):
        ali.send_message("sara", str(number))
    newest = sara.history("ali", limit=2)
    assert [m["body"] for m in newest] == ["3", "4"]
    older = sara.history("ali", limit=2, before_id=newest[0]["id"])
    assert [m["body"] for m in older] == ["1", "2"]
    assert omar.history("ali") == []


def test_long_history_is_cut_to_fit_one_frame(net):
    ali = net.user("ali")
    net.user("sara")
    for number in range(10):
        ali.send_message("sara", "😀" * 1999 + str(number))
    messages = ali.history("sara", limit=50)
    assert 0 < len(messages) < 10
    assert messages[-1]["body"].endswith("9")


def test_presence_lists_users_and_drops_silent_ones(make_network):
    net = make_network(heartbeat_interval=0.3, presence_timeout=1.0)
    ali, sara = net.user("ali"), net.user("sara")
    ali.wait_for("presence", lambda d: d["users"] == ["ali", "sara"])
    sara._presence.stop()  # heartbeats stop, but the TCP connection stays open
    ali.wait_for("presence", lambda d: d["users"] == ["ali"], timeout=5)


def test_second_login_replaces_the_first(net):
    first = net.user("ali")
    second = net.user("ali", new=False)
    first.wait_for("disconnected")
    sara = net.user("sara")
    sara.send_message("ali", "still there?")
    second.wait_for("message")
