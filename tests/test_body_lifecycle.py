import socket

from core.body import AndroidBody, NullBody


def _free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def test_null_body_close_is_safe_and_idempotent():
    body = NullBody()
    assert body.close() is True
    assert body.close() is True


def test_android_body_close_stops_udp_listener_thread():
    body = AndroidBody()
    assert body.start_udp_listener(_free_port(), lambda *_: None) is True
    thread = body._udp_thread
    assert thread is not None and thread.is_alive()

    assert body.close() is True
    assert body._udp_sock is None
    assert body._udp_thread is None
    assert not thread.is_alive()
    assert body.close() is True
