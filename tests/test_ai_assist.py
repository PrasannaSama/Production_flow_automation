import copy
import io
import urllib.error

import pytest
from PIL import Image

import ai_assist

_ask_openai_compat = ai_assist.ask_openai_compat


def _http_error(message, status=400):
    return urllib.error.HTTPError(
        'https://example.test/v1/chat/completions',
        status,
        'Bad Request',
        hdrs=None,
        fp=io.BytesIO(message.encode('utf-8')),
    )


def test_retry_with_backoff_uses_provider_delay_for_quota_error():
    calls = []
    sleeps = []

    def flaky():
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError(
                'Gemini error 429: {"error":{"code":429,"message":"Quota exceeded",'
                '"details":[{"@type":"type.googleapis.com/google.rpc.RetryInfo","retryDelay":"37s"}]}}'
            )
        return 'ok'

    result = ai_assist.retry_with_backoff(
        flaky,
        max_attempts=2,
        base_delay=2,
        max_delay=60,
        sleep_fn=sleeps.append,
    )

    assert result == 'ok'
    assert len(calls) == 2
    assert 37 <= sleeps[0] <= 38.5


def test_friendly_error_message_explains_gemini_quota():
    message = ai_assist.friendly_error_message(
        RuntimeError('Gemini error 429: You exceeded your current quota')
    )
    assert 'quota exceeded' in message.lower()
    assert 'billing' in message.lower()


def test_openai_compat_retries_new_model_parameter_error(monkeypatch):
    calls = []

    def fake_http(url, body, headers, timeout):
        calls.append((url, copy.deepcopy(body), headers, timeout))
        if len(calls) == 1:
            raise _http_error("Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead.")
        return {'choices': [{'message': {'content': '{"ok": true}'}}]}

    monkeypatch.setattr(ai_assist, '_http', fake_http)
    monkeypatch.setattr(ai_assist, 'ask_openai_compat', _ask_openai_compat)
    result = ai_assist.ask_openai_compat(
        'https://example.test/v1', 'test-key', 'o4-mini',
        Image.new('RGB', (32, 32), 'white'), 'return JSON', max_tokens=123,
    )

    assert result == '{"ok": true}'
    assert len(calls) == 2
    initial = calls[0][1]
    retry = calls[1][1]
    assert initial['max_tokens'] == 123
    assert initial['temperature'] == 0.1
    assert retry['max_completion_tokens'] == 123
    assert 'max_tokens' not in retry
    assert 'temperature' not in retry
    assert retry['response_format'] == {'type': 'json_object'}


def test_response_format_and_model_parameter_retries_compose(monkeypatch):
    calls = []

    def fake_http(url, body, headers, timeout):
        calls.append(copy.deepcopy(body))
        if len(calls) == 1:
            raise _http_error("Invalid parameter: response_format")
        if len(calls) == 2:
            raise _http_error("Unsupported parameter: max_tokens")
        return {'choices': [{'message': {'content': '{"ok": true}'}}]}

    monkeypatch.setattr(ai_assist, '_http', fake_http)
    monkeypatch.setattr(ai_assist, 'ask_openai_compat', _ask_openai_compat)
    result = ai_assist.ask_openai_compat(
        'https://example.test/v1', '', 'gpt-5-mini',
        Image.new('RGB', (16, 16), 'white'), 'return JSON',
    )

    assert result == '{"ok": true}'
    assert len(calls) == 3
    assert 'response_format' not in calls[1]
    assert 'response_format' not in calls[2]
    assert calls[2]['max_completion_tokens'] == 2048
    assert 'temperature' not in calls[2]


def test_unrelated_bad_request_is_not_retried(monkeypatch):
    calls = []

    def fake_http(url, body, headers, timeout):
        calls.append(copy.deepcopy(body))
        raise _http_error('The model does not exist.')

    monkeypatch.setattr(ai_assist, '_http', fake_http)
    monkeypatch.setattr(ai_assist, 'ask_openai_compat', _ask_openai_compat)
    with pytest.raises(RuntimeError, match='API error 400'):
        ai_assist.ask_openai_compat(
            'https://example.test/v1', '', 'missing-model',
            Image.new('RGB', (16, 16), 'white'), 'return JSON',
        )
    assert len(calls) == 1


def test_build_prompt_and_apply_ai_include_technical_specs():
    product = {
        'sku': 'PLANKS-JRG30-1',
        'brand': 'PLANKS',
        'unit': 'Pieces',
        'title': 'PLANKS Moulding07 JRG30-1',
        'specs': {'Model': 'JRG30-1', 'Material': 'WPC', 'Size': '1220 x 2440 mm'},
        'features': ['Interlocking edge'],
    }
    prompt = ai_assist.build_prompt(product)
    assert 'Material: WPC' in prompt
    assert '3-5 detailed technical sentences' in prompt

    updated = ai_assist.apply_ai(product, {
        'colour': 'Teak Brown',
        'finish': 'matte',
        'pattern': 'fluted',
        'features': ['Vertical fluted ribs'],
        'description': 'Teak brown fluted wall panel for interior accent walls.',
    })
    assert 'Material: WPC' in updated['description']
    assert 'Model: JRG30-1' in updated['description']
    assert 'Vertical fluted ribs' in updated['features']
