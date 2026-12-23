"""Newline-delimited JSON-RPC 2.0 framing for the studio backend.

Protocol rules:

- One JSON-RPC message per line, UTF-8 encoded, terminated by ``\n``.
- Nothing else may ever be written to stdout; diagnostics go to stderr or
  to notifications.
- Binary payloads (images, DDS, .effres, GLB) never travel over this
  channel; they are served through the ``studiofs`` protocol instead.
"""
from __future__ import annotations

import os
import traceback

import json
from typing import Any, BinaryIO, Callable, Dict, Iterator, Mapping, Optional

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

# Line length guard: control-plane messages stay small by contract.
MAX_LINE_BYTES = 4 * 1024 * 1024


class JsonRpcError(Exception):
    """Error raised inside a method handler; converted to a JSON-RPC error."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_error_object(self) -> Dict[str, Any]:
        error: Dict[str, Any] = {'code': self.code, 'message': self.message}
        if self.data is not None:
            error['data'] = self.data
        return error


def write_message(stream: BinaryIO, message: Mapping[str, Any]) -> None:
    """Write one JSON-RPC message as a single UTF-8 line and flush."""
    payload = json.dumps(message, ensure_ascii=False, separators=(',', ':'))
    stream.write(payload.encode('utf-8') + b'\n')
    stream.flush()


def write_result(stream: BinaryIO, request_id: Any, result: Any) -> None:
    write_message(stream, {'jsonrpc': '2.0', 'id': request_id, 'result': result})


def write_error(stream: BinaryIO, request_id: Any, error: JsonRpcError) -> None:
    write_message(
        stream,
        {'jsonrpc': '2.0', 'id': request_id, 'error': error.to_error_object()},
    )


def write_notification(stream: BinaryIO, method: str, params: Any = None) -> None:
    message: Dict[str, Any] = {'jsonrpc': '2.0', 'method': method}
    if params is not None:
        message['params'] = params
    write_message(stream, message)


def read_messages(stream: BinaryIO) -> Iterator[Any]:
    """Yield raw decoded JSON values from newline-delimited input.

    Lines longer than MAX_LINE_BYTES are skipped by reading and discarding;
    the caller never sees them. Unparseable lines are yielded as the sentinel
    ``_ParseFailure`` so the loop can answer with a parse error response.
    """
    for raw_line in stream:
        if len(raw_line) > MAX_LINE_BYTES:
            yield _ParseFailure()
            continue
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            yield json.loads(stripped.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            yield _ParseFailure()


class _ParseFailure:
    pass


PARSE_FAILURE = _ParseFailure


def invalid_params(message: str, data: Any = None) -> JsonRpcError:
    if data is None:
        data = {}
    return JsonRpcError(INVALID_PARAMS, message, data)


def method_not_found(method: str) -> JsonRpcError:
    return JsonRpcError(METHOD_NOT_FOUND, f'method not found: {method}')


MethodHandler = Callable[[Any], Any]


def dispatch(methods: Mapping[str, MethodHandler], request: Any) -> Optional[Dict[str, Any]]:
    """Dispatch one decoded JSON-RPC message.

    Returns the response object to write, or None when the input was a
    notification (no ``id``) or otherwise must not be answered.
    """
    if isinstance(request, PARSE_FAILURE) or not isinstance(request, dict):
        return {
            'jsonrpc': '2.0',
            'id': None,
            'error': JsonRpcError(PARSE_ERROR, 'parse error').to_error_object(),
        }

    request_id = request.get('id')
    is_notification = 'id' not in request
    method = request.get('method')

    def respond(result: Any = None, error: Optional[JsonRpcError] = None) -> Optional[Dict[str, Any]]:
        if is_notification:
            return None
        if error is not None:
            return {'jsonrpc': '2.0', 'id': request_id, 'error': error.to_error_object()}
        return {'jsonrpc': '2.0', 'id': request_id, 'result': result}

    if request.get('jsonrpc') != '2.0' or not isinstance(method, str):
        return respond(error=JsonRpcError(INVALID_REQUEST, 'invalid request'))

    handler = methods.get(method)
    if handler is None:
        return respond(error=method_not_found(method))

    params = request.get('params')
    try:
        result = handler(params)
    except JsonRpcError as exc:
        return respond(error=exc)
    except Exception as exc:  # noqa: BLE001 - Broad catch: top-level RPC guard reported to caller
        debug_file = os.environ.get('STUDIO_DEBUG_TRACEBACK_FILE')
        if debug_file:
            try:
                with open(debug_file, 'a', encoding='utf-8') as stream:
                    stream.write(f'\n[{method}]\n')
                    traceback.print_exc(file=stream)
            except OSError:
                pass
        return respond(error=JsonRpcError(INTERNAL_ERROR, f'internal error: {exc}'))
    return respond(result=result)
