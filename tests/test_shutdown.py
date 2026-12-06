import contextlib
import importlib.util
import io
from pathlib import Path
import socket
import socketserver
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('setup_shutdown', ROOT/'setup'/'install_runtime.py')
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class ShutdownTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root/'token.txt').write_text('token', encoding='ascii')
        self.marker = self.root/'runtime_version.txt'
        self.marker.write_text('old')
        self.output = io.StringIO()
        self.stack = contextlib.ExitStack()
        self.stack.enter_context(contextlib.redirect_stdout(self.output))
        self.stack.enter_context(patch.object(mod, 'SERVER_REPLY_TIMEOUT', .1))
    def tearDown(self):
        self.stack.close()
        self.tmp.cleanup()
    def serve(self, respond):
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                line = self.rfile.readline(4096)
                if line:
                    respond(self, line)
        class TCP(socketserver.ThreadingTCPServer):
            daemon_threads = True
        server = TCP(('127.0.0.1',0),Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval':.02}, daemon=True)
        thread.start()
        def close():
            server.shutdown(); server.server_close(); thread.join()
        self.stack.callback(close)
        self.stack.enter_context(patch.object(mod,'SERVER_ADDRESS',server.server_address))
        return server
    def test_not_listening(self):
        with patch.object(mod,'server_is_listening',return_value=False):
            mod.stop_server(self.root)
        self.assertIn('not running',self.output.getvalue())
    def test_server_ack_then_port_closed(self):
        def respond(h,line):
            self.assertEqual(line,b'token\tshutdown\n')
            h.wfile.write(b'OK\n')
            h.server.shutdown(); h.server.server_close()
        self.serve(respond)
        mod.stop_server(self.root)
        self.assertIn('Previous server stopped',self.output.getvalue())
    def test_older_server_closes_without_ack(self):
        def respond(h,line):
            h.server.shutdown(); h.server.server_close()
        self.serve(respond)
        mod.stop_server(self.root)
        self.assertIn('Previous server stopped',self.output.getvalue())
    def test_busy_server_refusal_preserves_installation(self):
        self.serve(lambda h,line:h.wfile.write(b'ERR\tProcessing%20in%20progress\n'))
        installer = mod.Installer(self.root,'curl.exe',ROOT)
        with self.assertRaisesRegex(RuntimeError,'Processing in progress'):
            installer.install()
        self.assertEqual(self.marker.read_text(),'old')
    def test_silent_server_retries_without_modifying_runtime(self):
        requests=[]
        def respond(h,line):
            requests.append(line); time.sleep(.25)
        self.serve(respond)
        installer=mod.Installer(self.root,'curl.exe',ROOT)
        with patch.object(mod,'wait_for_server_stop',return_value=False):
            with self.assertRaisesRegex(RuntimeError,'server did not stop'):
                installer.install()
        self.assertEqual(len(requests),mod.SERVER_STOP_ATTEMPTS)
        self.assertEqual(self.marker.read_text(),'old')
    def test_timeout_not_considered_stopped(self):
        with patch.object(mod.socket,'create_connection',side_effect=TimeoutError('timed out')):
            self.assertTrue(mod.server_is_listening())
    def test_missing_token_does_not_change_runtime(self):
        (self.root/'token.txt').unlink()
        with patch.object(mod,'server_is_listening',return_value=True):
            with self.assertRaisesRegex(RuntimeError,'Cannot read server token'):
                mod.Installer(self.root,'curl.exe',ROOT).install()
        self.assertEqual(self.marker.read_text(),'old')

class WindowsListenerTests(unittest.TestCase):
    def test_table_parsing(self):
        import struct
        def row(state, host, port, pid):
            return struct.pack('<6I', state, struct.unpack('<I',socket.inet_aton(host))[0], socket.htons(port),0,0,pid)
        data = struct.pack('<I',4) + row(2,'127.0.0.1',48371,123) + row(2,'0.0.0.0',48371,456) + row(11,'127.0.0.1',48371,0) + row(2,'127.0.0.1',99,789)
        self.assertEqual(list(mod.parse_tcp_listener_rows(data)), [('127.0.0.1',48371,123),('0.0.0.0',48371,456),('127.0.0.1',99,789)])
    def test_truncated_table(self):
        with self.assertRaises(OSError): list(mod.parse_tcp_listener_rows(b'\x01\x00\x00\x00'))
    def test_no_listener_never_probes_tcp(self):
        with patch.object(mod.sys,'platform','win32'), patch.object(mod,'windows_tcp_listener_rows',return_value=[('127.0.0.1',99,1)]), patch.object(mod.socket,'create_connection',side_effect=TimeoutError) as conn:
            self.assertFalse(mod.server_is_listening()); conn.assert_not_called()
    def test_wildcard_listener_detected(self):
        with patch.object(mod.sys,'platform','win32'), patch.object(mod,'windows_tcp_listener_rows',return_value=[('0.0.0.0',48371,1)]):
            self.assertTrue(mod.server_is_listening())
    def test_table_failure_falls_back_conservatively(self):
        with patch.object(mod.sys,'platform','win32'), patch.object(mod,'windows_tcp_listener_rows',side_effect=OSError('unavailable')), patch.object(mod.socket,'create_connection',side_effect=TimeoutError):
            self.assertTrue(mod.server_is_listening())
    def test_closed_port_allows_install_without_token(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(mod.sys,'platform','win32'), patch.object(mod,'windows_tcp_listener_rows',return_value=[]), patch.object(mod.socket,'create_connection',side_effect=TimeoutError) as conn:
            mod.stop_server(Path(tmp)); conn.assert_not_called()
