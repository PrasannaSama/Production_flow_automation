"""Regression, resume, page-selection, and autodetect tests against the baseline."""
import json
import os

import autodetect
import fixtures
import ingest
import pytest
import smart_reader


def test_read_pdf_matches_golden_baseline(tmp_path):
    golden_path = os.path.join(os.path.dirname(__file__), 'golden_read_pdf.json')
    golden = json.load(open(golden_path, encoding='utf8'))

    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'cat.pdf'))
    out = str(tmp_path / 'job')
    prods, notes = smart_reader.read_pdf(
        pdf, out, provider='openai', brand='Acme', product_name='Panel',
        stock=50, default_price=99.0, ask=fixtures.fake_ask(),
    )
    assert prods == golden['products']
    assert notes == golden['notes']
    assert sorted(os.listdir(os.path.join(out, 'images'))) == golden['images']
    assert sorted(os.listdir(os.path.join(out, 'pages'))) == golden['caches']


def test_read_pages_matches_golden_and_adds_source_metadata(tmp_path):
    golden_path = os.path.join(os.path.dirname(__file__), 'golden_read_pdf.json')
    golden = json.load(open(golden_path, encoding='utf8'))

    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'cat.pdf'))
    job = ingest.build_job([ingest.FileInput(name='cat.pdf', path=pdf)], str(tmp_path / 'work'))
    assert job.is_single_pdf is True
    assert len(job.pages) == 3

    prods, notes = smart_reader.read_pages(
        job, provider='openai', brand='Acme', product_name='Panel',
        stock=50, default_price=99.0, ask=fixtures.fake_ask(),
    )
    assert notes == golden['notes']
    assert len(prods) == len(golden['products'])
    for got, exp in zip(prods, golden['products']):
        for k, v in exp.items():
            assert got[k] == v
        assert got['source_file'] == 'cat.pdf'
        assert got['source_ref'].startswith('Page ')


def test_page_selection_and_resume_with_stale_cache_invalidation(tmp_path):
    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'cat.pdf'))
    job = ingest.build_job([ingest.FileInput(name='cat.pdf', path=pdf)], str(tmp_path / 'work'))

    calls = []
    real_ask = fixtures.fake_ask()

    def flaky_ask(img, prompt):
        calls.append(prompt)
        if len(calls) == 2:
            raise RuntimeError('Simulated 429 rate limit on page 2')
        return real_ask(img, prompt)

    p1, n1 = smart_reader.read_pages(job, provider='openai', brand='Acme', ask=flaky_ask, max_attempts=1, fallback_local=False)
    assert len(p1) == 1
    assert any('Page 2' in n for n in n1)
    assert len(calls) == 3  # page 1 ok, page 2 failed, page 3 ok

    calls.clear()
    p2, n2 = smart_reader.read_pages(job, provider='openai', brand='Acme', ask=flaky_ask)
    assert len(p2) == 3
    assert n2 == []
    assert len(calls) == 1  # only page 2 was re-queried!

    # Page selection: only page 1
    calls.clear()
    p_sub, _ = smart_reader.read_pages(job, provider='openai', brand='Acme', pages=[1], ask=flaky_ask)
    assert [p['specs']['Model'] for p in p_sub] == ['KS2311']
    assert len(calls) == 0  # served from cache

    # Modify page hash -> stale cache must be invalidated
    job.pages[0].sha256 = 'changed_hash'
    p_stale, _ = smart_reader.read_pages(job, provider='openai', brand='Acme', pages=[1], ask=flaky_ask)
    assert len(calls) == 1
    assert [p['specs']['Model'] for p in p_stale] == ['KS2311']


@pytest.mark.parametrize('auth_error', ['API error 401: invalid key', 'API error 403: access denied'])
def test_ai_auth_failure_stops_after_first_page_request(tmp_path, auth_error):
    pdf = fixtures.make_catalog_pdf(str(tmp_path / 'catalog.pdf'))
    job = ingest.build_job([ingest.FileInput(name='catalog.pdf', path=pdf)], str(tmp_path / 'work'))
    calls = []

    def rejected_request(_image, _prompt):
        calls.append(True)
        raise RuntimeError(auth_error)

    with pytest.raises(smart_reader.AIAuthenticationError, match='stopped to avoid repeating'):
        smart_reader.read_pages(job, provider='openai', ask=rejected_request)

    assert len(calls) == 1


def test_two_different_pdfs_same_name_do_not_collide(tmp_path):
    import pymupdf as fitz

    pdf_a = str(tmp_path / 'a.pdf')
    pdf_b = str(tmp_path / 'b.pdf')
    fixtures.make_catalog_pdf(pdf_a)

    doc = fitz.open()
    pg = doc.new_page()
    pg.insert_text((60, 80), 'SKU-999 Different Product', fontsize=20)
    pg.insert_image(fitz.Rect(80, 140, 320, 380), stream=fixtures.png_bytes(fixtures.product_picture((10, 120, 200))))
    doc.save(pdf_b); doc.close()

    work = str(tmp_path / 'work')
    job_a = ingest.build_job([ingest.FileInput(name='catalog.pdf', path=pdf_a)], work)
    job_b = ingest.build_job([ingest.FileInput(name='catalog.pdf', path=pdf_b)], work)

    assert job_a.job_id != job_b.job_id
    assert job_a.out_dir != job_b.out_dir

    pa, _ = smart_reader.read_pages(job_a, provider='openai', brand='Acme', ask=fixtures.fake_ask())
    pb, _ = smart_reader.read_pages(job_b, provider='openai', brand='Acme', ask=fixtures.fake_ask())
    assert [p['specs']['Model'] for p in pa] == ['KS2311', 'GL-3007', 'GL-3008']
    assert [p['specs']['Model'] for p in pb] == ['SKU-999']


def test_autodetect_on_non_pdf_job(tmp_path):
    tree = json.load(open(os.path.join(os.path.dirname(os.path.dirname(__file__)), 'catalog_tree.json'), encoding='utf8'))
    csv_path = str(tmp_path / 'fluted_panel.csv')
    with open(csv_path, 'w', encoding='utf8') as f:
        f.write('Code,Price\nGL-3007,1250\n')
    job = ingest.build_job([ingest.FileInput(name='MNH_fluted_panel.csv', path=csv_path)], str(tmp_path / 'work'))
    det = autodetect.detect_job(job, tree)
    assert det['product_name']
    assert det['brand_name']
