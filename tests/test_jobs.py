import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from qgis.PyQt.QtCore import QEventLoop, QTimer
from qgis.PyQt.QtNetwork import QHostAddress, QTcpServer
from qgis.testing import start_app

from src.jobs import MAX_JSON_SIZE, JsonRequest, read_template, write_template

APP = start_app()


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.server = QTcpServer()
        self.addCleanup(self.server.deleteLater)
        self.addCleanup(self.server.close)
        self.assertTrue(self.server.listen(QHostAddress("127.0.0.1"), 0))
        self.base = f"http://127.0.0.1:{self.server.serverPort()}"
        self.server.newConnection.connect(self.respond)

    def respond(self):
        socket = self.server.nextPendingConnection()

        def send():
            socket.readAll()
            body = self.body
            header = (
                f"HTTP/1.1 {self.status}\r\nContent-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n"
            )
            socket.write(header.encode("ascii") + body)
            socket.disconnectFromHost()

        socket.readyRead.connect(send)

    def fetch(self, path, body, status="200 OK"):
        self.body, self.status = body, status
        replies = []
        loop = QEventLoop()
        timer = QTimer(loop)
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        request = JsonRequest(self.base + path, lambda data, error: replies.append((data, error)))
        request.reply.finished.connect(loop.quit)
        timer.start(5000)
        loop.exec()
        self.assertEqual(len(replies), 1)
        return replies[0]

    def test_json_and_size_boundary(self):
        body = '{"nome":"Água"}'.encode()
        data, error = self.fetch("/limite", body.ljust(MAX_JSON_SIZE))
        self.assertIsNone(error)
        self.assertEqual(data, {"nome": "Água"})

    def test_invalid_or_oversized_replies_do_not_block_the_next_request(self):
        for path, body, status in [
            ("/grande", b"{}".ljust(MAX_JSON_SIZE + 1), "200 OK"),
            ("/invalido", b'{"data":', "200 OK"),
            ("/erro", b"{}", "503 Service Unavailable"),
        ]:
            with self.subTest(path=path):
                data, error = self.fetch(path, body, status)
                self.assertIsNone(data)
                self.assertIsInstance(error, ValueError)
        self.assertEqual(self.fetch("/ok", b'{"id":42}'), ({"id": 42}, None))

    def test_cancel_does_not_call_the_consumer(self):
        self.body, self.status = b"{}", "200 OK"
        callback = Mock()
        request = JsonRequest(self.base + "/cancelar", callback)
        request.cancel()
        APP.processEvents()
        callback.assert_not_called()


class TemplateTests(unittest.TestCase):
    def test_rejects_oversized_file_before_decoding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "modelo.json"
            path.write_bytes(b"{}".ljust(MAX_JSON_SIZE + 1))
            with self.assertRaises(ValueError):
                read_template(path)

    def test_incomplete_template_is_removed_on_write_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "modelo.json"
            with (
                path.open("xb") as stream,
                patch.object(Path, "open", return_value=stream),
                patch.object(stream, "write", side_effect=OSError("disco cheio")),
                self.assertRaises(OSError),
            ):
                write_template(path, b"{}")
            self.assertFalse(path.exists())
