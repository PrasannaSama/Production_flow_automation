"""Pytest configuration: block all outbound network sockets and live AI API calls."""
import os
import socket
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ai_assist


@pytest.fixture(autouse=True)
def _block_network_and_ai(monkeypatch):
    def _no_net(*args, **kwargs):
        raise AssertionError('Tests must not open network connections')

    monkeypatch.setattr(socket, 'create_connection', _no_net)

    for fn in ('ask_gemini', 'ask_openai_compat', 'ask_ollama', 'gemini_pick_model', 'list_openai_models'):
        monkeypatch.setattr(ai_assist, fn, _no_net)
