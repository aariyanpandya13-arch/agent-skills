"""Shared deterministic fixtures for the safety test suite."""
import io
import os
import socket
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import bot

_NETWORK_GUARDS = []

def start_network_guards():
    """Block accidental network/DNS access for the duration of a test module."""
    global _NETWORK_GUARDS
    _NETWORK_GUARDS = [
        patch.object(socket.socket, "connect", side_effect=AssertionError("network access forbidden in unit tests")),
        patch.object(socket, "getaddrinfo", side_effect=AssertionError("DNS/network access forbidden in unit tests")),
    ]
    for guard in _NETWORK_GUARDS:
        guard.start()

def stop_network_guards():
    for guard in reversed(_NETWORK_GUARDS):
        guard.stop()
    _NETWORK_GUARDS.clear()

BASE_ENV = {"T212_API_KEY": "test-key", "T212_API_SECRET": "test-secret"}

def position(ticker="AAPL_US_EQ", quantity=0):
    return {"instrument": {"ticker": ticker}, "quantity": quantity}

def order(ticker="AAPL_US_EQ", status="NEW", side="BUY"):
    return {"ticker": ticker, "status": status, "side": side}

class Response:
    def __init__(self, payload, status_code=200, error=None):
        self.payload, self.status_code, self.error = payload, status_code, error
    def raise_for_status(self):
        if self.error:
            raise self.error
    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload

class FakeSession:
    def __init__(self, positions=None, orders=None, post_response=None, post_error=None):
        self.responses = [Response(positions if positions is not None else []),
                          Response(orders if orders is not None else [])]
        self.post_response = post_response or Response({"id": 123})
        self.post_error = post_error
        self.get_calls = []
        self.post_calls = []
    def get(self, url, **kwargs):
        self.get_calls.append((url, kwargs))
        if not self.responses:
            raise AssertionError("unexpected GET")
        return self.responses.pop(0)
    def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        if self.post_error:
            raise self.post_error
        return self.post_response

class RunHarness(unittest.TestCase):
    """Shared quiet runner; a temporary isolated safety-state directory is default."""
    def run_quietly(self, session, environ=None):
        output, errors = io.StringIO(), io.StringIO()
        env = BASE_ENV if environ is None else environ
        if "T212_STATE_DIR" not in env:
            with tempfile.TemporaryDirectory() as state_dir:
                env = env | {"T212_STATE_DIR": state_dir}
                with redirect_stdout(output), redirect_stderr(errors):
                    result = bot.run(env, session=session)
        else:
            with redirect_stdout(output), redirect_stderr(errors):
                result = bot.run(env, session=session)
        return result, output.getvalue(), errors.getvalue()
