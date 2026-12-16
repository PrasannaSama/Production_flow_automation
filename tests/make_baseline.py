"""Run ONCE against the original smart_reader.py to record its output (golden file for the regression test)."""
import json, os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
import fixtures
import smart_reader

with tempfile.TemporaryDirectory() as d:
    pdf = fixtures.make_catalog_pdf(os.path.join(d, 'cat.pdf'))
    out = os.path.join(d, 'job')
    prods, notes = smart_reader.read_pdf(pdf, out, provider='openai', brand='Acme', product_name='Panel',
                                         stock=50, default_price=99.0, ask=fixtures.fake_ask())
    imgs = sorted(os.listdir(os.path.join(out, 'images')))
    caches = sorted(os.listdir(os.path.join(out, 'pages')))
json.dump({'products': prods, 'notes': notes, 'images': imgs, 'caches': caches},
          open(os.path.join(HERE, 'golden_read_pdf.json'), 'w', encoding='utf8'), indent=1)
print(len(prods), 'products', notes, imgs, caches)
