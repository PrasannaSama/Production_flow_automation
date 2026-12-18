"""Offline tests for AI retry, timeout, 503 handling, partial preservation, concurrency, and local fallback."""
import json
import os
import threading
import time
import urllib.error

import pytest

import ai_assist
import fixtures
import ingest
import smart_reader


def test_retry_succeeds_after_timeout_and_503(tmp_path):
    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'cat.pdf'))
    job = ingest.build_job([ingest.FileInput(name='cat.pdf', path=pdf)], str(tmp_path / 'work'))

    attempts = {'n': 0}
    real_ask = fixtures.fake_ask()

    def flaky(img, prompt):
        attempts['n'] += 1
        if attempts['n'] == 1:
            raise TimeoutError('The read operation timed out')
        if attempts['n'] == 2:
            raise RuntimeError('Gemini error 503: model experiencing high demand')
        return real_ask(img, prompt)

    prods, notes = smart_reader.read_pages(
        job, provider='openai', brand='Acme', pages=[1],
        ask=flaky, max_attempts=3, max_concurrency=1, sleep_fn=lambda _: None,
    )
    assert attempts['n'] == 3
    assert [p['specs']['Model'] for p in prods] == ['KS2311']
    assert notes == []


def test_permanent_api_error_does_not_retry(tmp_path):
    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'cat.pdf'))
    job = ingest.build_job([ingest.FileInput(name='cat.pdf', path=pdf)], str(tmp_path / 'work'))

    attempts = {'n': 0}

    def bad_key(img, prompt):
        attempts['n'] += 1
        raise RuntimeError('Gemini error 401: invalid API key')

    with pytest.raises(smart_reader.AIAuthenticationError):
        smart_reader.read_pages(
            job, provider='openai', brand='Acme', pages=[1],
            ask=bad_key, max_attempts=3, max_concurrency=1, sleep_fn=lambda _: None,
        )
    assert attempts['n'] == 1


def test_gemini_quota_error_is_reported_as_actionable_note(tmp_path):
    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'cat.pdf'))
    job = ingest.build_job([ingest.FileInput(name='cat.pdf', path=pdf)], str(tmp_path / 'work'))

    def quota_exceeded(img, prompt):
        raise RuntimeError('Gemini error 429: You exceeded your current quota')

    prods, notes = smart_reader.read_pages(
        job, provider='openai', brand='Acme', pages=[1],
        ask=quota_exceeded, max_attempts=2, max_concurrency=1,
        fallback_local=False, sleep_fn=lambda _: None,
    )

    assert prods == []
    assert len(notes) == 1
    assert 'quota exceeded' in notes[0].lower()
    assert 'billing' in notes[0].lower()


def test_partial_results_preserved_and_failed_page_retried_without_duplicates(tmp_path):
    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'cat.pdf'))
    job = ingest.build_job([ingest.FileInput(name='cat.pdf', path=pdf)], str(tmp_path / 'work'))

    real_ask = fixtures.fake_ask()
    calls = []

    def fail_page2(img, prompt):
        calls.append(prompt)
        if 'GL-3008' in prompt:
            raise TimeoutError('timed out')
        return real_ask(img, prompt)

    p1, n1 = smart_reader.read_pages(
        job, provider='openai', brand='Acme', ask=fail_page2,
        max_attempts=2, max_concurrency=1, fallback_local=False, sleep_fn=lambda _: None,
    )
    assert [p['specs']['Model'] for p in p1] == ['KS2311']
    assert any('Page 2' in n for n in n1)
    assert os.path.exists(os.path.join(job.out_dir, 'pages', 'p001.json'))
    assert not os.path.exists(os.path.join(job.out_dir, 'pages', 'p002.json'))

    # Retry: only page 2 is queried, no duplicates
    calls.clear()
    p2, n2 = smart_reader.read_pages(
        job, provider='openai', brand='Acme',
        ask=lambda img, p: (calls.append(p), real_ask(img, p))[1],
        max_attempts=2, max_concurrency=1, sleep_fn=lambda _: None,
    )
    assert len(calls) == 1
    assert [p['specs']['Model'] for p in p2] == ['KS2311', 'GL-3007', 'GL-3008']
    assert n2 == []


def test_local_fallback_when_ai_retries_exhausted(tmp_path):
    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'cat.pdf'))
    job = ingest.build_job([ingest.FileInput(name='cat.pdf', path=pdf)], str(tmp_path / 'work'))

    def always_timeout(img, prompt):
        raise TimeoutError('timed out')

    prods, notes = smart_reader.read_pages(
        job, provider='openai', brand='Acme', pages=[2],
        ask=always_timeout, max_attempts=2, max_concurrency=1,
        fallback_local=True, sleep_fn=lambda _: None,
    )
    assert [p['specs']['Model'] for p in prods] == ['GL-3007', 'GL-3008']
    assert all(p['extraction_source'].startswith('local_fallback') for p in prods)
    assert all(p['price'] is None for p in prods)
    assert all(p.get('images') and os.path.isfile(os.path.join(job.out_dir, p['images'][0])) for p in prods)
    assert all(p.get('active_image') and os.path.isfile(os.path.join(job.out_dir, p['active_image'])) for p in prods)
    assert any('local' in n.lower() for n in notes)


def test_concurrency_limit_respected(tmp_path):
    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'cat.pdf'))
    job = ingest.build_job([ingest.FileInput(name='cat.pdf', path=pdf)], str(tmp_path / 'work'))

    lock = threading.Lock()
    active = {'cur': 0, 'max': 0}
    real_ask = fixtures.fake_ask()

    def slow_ask(img, prompt):
        with lock:
            active['cur'] += 1
            active['max'] = max(active['max'], active['cur'])
        time.sleep(0.03)
        try:
            return real_ask(img, prompt)
        finally:
            with lock:
                active['cur'] -= 1

    prods, _ = smart_reader.read_pages(
        job, provider='openai', brand='Acme', ask=slow_ask,
        max_concurrency=2, sleep_fn=lambda _: None,
    )
    assert len(prods) == 3
    assert active['max'] <= 2


def test_misclassified_lifestyle_photo_page_recovers_via_local_fallback(tmp_path):
    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'cat.pdf'))
    job = ingest.build_job([ingest.FileInput(name='cat.pdf', path=pdf)], str(tmp_path / 'work'))

    def misclassify(_img, _prompt):
        return json.dumps({'page_type': 'lifestyle_photo', 'products': []})

    prods, notes = smart_reader.read_pages(
        job, provider='openai', brand='Acme', pages=[2],
        ask=misclassify, max_attempts=1, max_concurrency=1,
        fallback_local=True, sleep_fn=lambda _: None,
    )
    assert [p['specs']['Model'] for p in prods] == ['GL-3007', 'GL-3008']
    assert any('local' in n.lower() for n in notes)
