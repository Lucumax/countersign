"""A console must refuse to start on a port that already has a listener (Windows lets a second bind share a port by default)."""
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from countersign.approve.app import PortInUse, UiServer
from tests.test_harness import Rig


class _Quiet(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass


def test_a_second_console_on_the_same_port_refuses_to_start(tmp_path):
    rig = Rig(tmp_path)
    first = UiServer(rig.h)
    first.start()
    try:
        second = UiServer(rig.h, port=first.port)
        with pytest.raises(PortInUse) as e:
            second.start()
        assert str(first.port) in str(e.value) and "--port" in str(e.value)
        assert second._httpd is None  # nothing half-started that stop() would have to clean up
        second.stop()
    finally:
        first.stop()


def test_a_stale_listener_started_the_old_way_also_blocks_the_new_console(tmp_path):
    """The case seen on Windows: an older ThreadingHTTPServer (SO_REUSEADDR set, as before this fix) already listens on the port."""
    assert ThreadingHTTPServer.allow_reuse_address  # the stdlib default that caused the shared bind
    stale = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    try:
        port = stale.server_address[1]
        ui = UiServer(Rig(tmp_path).h, port=port)
        with pytest.raises(PortInUse):
            ui.start()
    finally:
        stale.server_close()


def test_port_zero_still_picks_a_free_port_and_a_stopped_port_can_be_used_again(tmp_path):
    rig = Rig(tmp_path)
    a = UiServer(rig.h)
    a.start()
    port = a.port
    a.stop()
    b = UiServer(rig.h, port=port)
    try:
        b.start()
        assert b.port == port
        with socket.create_connection(("127.0.0.1", port), timeout=5):
            pass
    finally:
        b.stop()


def test_the_demo_command_exits_2_with_a_plain_message_when_its_port_is_busy(tmp_path, capsys):
    import demo.__main__ as demo_main

    stale = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    try:
        port = stale.server_address[1]
        assert demo_main.main(["--port", str(port), "--workdir", str(tmp_path / "w")]) == 2
        err = capsys.readouterr().err
        assert f"port {port}" in err and "--port" in err
    finally:
        stale.server_close()
