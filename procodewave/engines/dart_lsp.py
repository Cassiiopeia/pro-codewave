"""Minimal client of the Dart analysis server (LSP over stdio)"""
import json
import pathlib
import queue
import subprocess
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Optional

# the server is idle when no analysis started again for this long
_SETTLE_SECONDS = 2.0


class DartServerError(RuntimeError):
    """The server stopped or did not answer in time"""


class DartServer:
    def __init__(self, dart: str, root: pathlib.Path, cache: pathlib.Path, request_timeout_seconds: int = 120):
        self._timeout = request_timeout_seconds
        self._last_id = 0
        self._waiting: Dict[int, 'queue.Queue'] = {}
        self._running_analyses = 0
        self._last_analysis_change = 0.0
        self._process = subprocess.Popen(
            [dart, 'language-server', '--protocol=lsp', '--suppress-analytics', f'--cache={cache}'], cwd=str(root),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._read, daemon=True).start()
        uri = root.as_uri()
        self.request('initialize', {
            'processId': None, 'rootUri': uri, 'workspaceFolders': [{'uri': uri, 'name': root.name}],
            'capabilities': {'window': {'workDoneProgress': True},
                             'textDocument': {'documentSymbol': {'hierarchicalDocumentSymbolSupport': True}}}})
        self._send({'method': 'initialized', 'params': {}})

    def _send(self, message: Dict[str, Any]) -> None:
        data = json.dumps(dict(message, jsonrpc='2.0')).encode()
        try:
            self._process.stdin.write(b'Content-Length: %d\r\n\r\n' % len(data) + data)
            self._process.stdin.flush()
        except OSError as error:
            raise DartServerError(f'the Dart analysis server stopped: {error}')

    def _read(self) -> None:
        try:
            self._read_messages()
        except ValueError:  # a message cut short because the server was stopped
            pass
        finally:  # end of stream or a broken message: wake whoever waits
            for waiter in list(self._waiting.values()):
                waiter.put(None)

    def _read_messages(self) -> None:
        stream = self._process.stdout
        while True:
            length = 0
            for line in iter(stream.readline, b'\r\n'):
                if not line:
                    return
                if line.lower().startswith(b'content-length'):
                    length = int(line.split(b':')[1])
            self._receive(json.loads(stream.read(length)))

    def _receive(self, message: Dict[str, Any]) -> None:
        if 'id' in message and 'method' in message:  # request from the server: accept with an empty answer
            self._send({'id': message['id'], 'result': None})
        elif 'id' in message:
            waiter = self._waiting.pop(message['id'], None)
            if waiter:
                waiter.put(message)
        elif message.get('method') == '$/progress':
            kind = message['params']['value'].get('kind')
            if kind in ('begin', 'end'):
                self._running_analyses += 1 if kind == 'begin' else -1
                self._last_analysis_change = time.monotonic()

    @contextmanager
    def opened(self, file: pathlib.Path):
        """An open file stays resolved: without this every question about it resolves the file again"""
        uri = file.as_uri()
        text = file.read_text(encoding='utf-8', errors='replace')
        self._send({'method': 'textDocument/didOpen',
                    'params': {'textDocument': {'uri': uri, 'languageId': 'dart', 'version': 1, 'text': text}}})
        try:
            yield
        finally:
            self._send({'method': 'textDocument/didClose', 'params': {'textDocument': {'uri': uri}}})

    def request(self, method: str, params: Dict[str, Any]) -> Any:
        """None when the server answers with an error for this one request"""
        self._last_id += 1
        waiter: 'queue.Queue' = queue.Queue()
        self._waiting[self._last_id] = waiter
        self._send({'id': self._last_id, 'method': method, 'params': params})
        try:
            answer: Optional[Dict[str, Any]] = waiter.get(timeout=self._timeout)
        except queue.Empty:
            raise DartServerError(f'no answer to {method} within {self._timeout}s')
        if answer is None:
            raise DartServerError('the Dart analysis server stopped')
        return answer.get('result')

    def wait_until_analyzed(self, timeout_seconds: int = 600) -> None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            is_idle = self._last_analysis_change and self._running_analyses <= 0
            if is_idle and time.monotonic() - self._last_analysis_change > _SETTLE_SECONDS:
                return
            if self._process.poll() is not None:
                raise DartServerError('the Dart analysis server stopped')
            time.sleep(0.2)
        raise DartServerError(f'analysis did not finish within {timeout_seconds}s')

    def close(self) -> None:
        self._process.kill()
        self._process.wait()
