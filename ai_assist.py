"""ai_assist.py - OPTIONAL: let a vision AI look at each product picture and fill in colour, pattern,
features and description (instead of typing them in the Step 2 table).

Two free options (the seller chooses one):
  1) Gemini  - free key from https://aistudio.google.com  (Get API key). Needs internet.
               NOTE: on Google's free tier, Google may use the data you send to improve its products.
               We send ONLY the product picture and the product code/size - never login or prices.
  2) Ollama  - runs a vision model on your own computer (https://ollama.com). No key, no internet, private.
               Needs a reasonably strong PC (8 GB+ RAM; slow without a graphics card).

The AI is told to describe ONLY what is visible and never to invent material, waterproofing, price, etc.
Everything it writes lands in the editable table, so a person still has the last word.
"""
import base64, io, json, random, re, socket, time, urllib.error, urllib.request
from PIL import Image

GEMINI = 'https://generativelanguage.googleapis.com/v1beta'


def is_transient_error(exc):
    """True for timeouts, 429, and 5xx server overload; False for permanent 4xx/auth errors."""
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (429, 500, 502, 503, 504)
    if isinstance(exc, urllib.error.URLError):
        return True
    msg = str(exc).lower()
    if any(k in msg for k in ('400', '401', '403', '404', 'invalid api key', 'api key not valid')):
        return False
    return any(k in msg for k in ('timed out', 'timeout', '503', '429', '502', '504', 'high demand', 'temporarily'))


def retry_with_backoff(fn, max_attempts=3, base_delay=2.0, max_delay=20.0, sleep_fn=time.sleep):
    """Retry fn() on transient errors using exponential backoff with jitter."""
    last_exc = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if not is_transient_error(exc) or attempt >= max_attempts - 1:
                raise
            delay = min(max_delay, base_delay * (2 ** attempt)) + random.uniform(0, 0.5 * base_delay)
            sleep_fn(delay)
    raise last_exc


def _jpeg_b64(src, max_side=768):
    im = src.convert('RGB') if hasattr(src, 'convert') else Image.open(src).convert('RGB')
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, 'JPEG', quality=88)
    return base64.b64encode(buf.getvalue()).decode()


def _http(url, body=None, headers=None, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Content-Type': 'application/json', **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8'))


# ------------------------------------------------------------------ Gemini
def gemini_pick_model(key):
    """Ask Google which models this key can use and pick a current 'flash' text+vision model."""
    data = _http(f'{GEMINI}/models?pageSize=200', headers={'x-goog-api-key': key})
    names = [m['name'].split('/')[-1] for m in data.get('models', [])
             if 'generateContent' in m.get('supportedGenerationMethods', [])]
    ok = [n for n in names if 'flash' in n and not any(x in n for x in ('image', 'lite', 'tts', 'live', 'audio', 'preview-0', 'thinking', 'exp'))]
    if not ok:
        ok = [n for n in names if 'flash' in n and 'image' not in n]
    if not ok:
        raise RuntimeError('No suitable Gemini model found for this key.')
    # prefer the highest version number
    def ver(n):
        m = re.search(r'(\d+(?:\.\d+)?)', n)
        return float(m.group(1)) if m else 0
    return sorted(ok, key=lambda n: (ver(n), n), reverse=True)[0]


def ask_gemini(key, model, image_path, prompt, max_side=768, max_tokens=2048, timeout=60, max_attempts=3):
    body = {'contents': [{'parts': [{'text': prompt},
                                    {'inline_data': {'mime_type': 'image/jpeg', 'data': _jpeg_b64(image_path, max_side)}}]}],
            'generationConfig': {'temperature': 0.1, 'responseMimeType': 'application/json', 'maxOutputTokens': max_tokens}}

    def _call():
        try:
            data = _http(f'{GEMINI}/models/{model}:generateContent', body, {'x-goog-api-key': key}, timeout=timeout)
            return data['candidates'][0]['content']['parts'][0]['text']
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                raise
            msg = e.read().decode('utf-8', 'ignore')[:300]
            raise RuntimeError(f'Gemini error {e.code}: {msg}') from e

    try:
        return retry_with_backoff(_call, max_attempts=max_attempts)
    except urllib.error.HTTPError as e:
        msg = e.read().decode('utf-8', 'ignore')[:300]
        raise RuntimeError(f'Gemini error {e.code}: {msg}') from e


# ------------------------------------------------------------------ Ollama (local)
def ask_ollama(model, image_path, prompt, host='http://localhost:11434', max_side=640):
    body = {'model': model, 'stream': False, 'format': 'json',
            'messages': [{'role': 'user', 'content': prompt, 'images': [_jpeg_b64(image_path, max_side)]}]}
    try:
        data = _http(f'{host}/api/chat', body, timeout=600)
    except urllib.error.URLError:
        raise RuntimeError('Cannot reach Ollama. Install it from ollama.com, start it, and run: ollama pull ' + model)
    return data['message']['content']


# ------------------------------------------------------------------ any "OpenAI-compatible" API
# OpenRouter, Groq, Mistral, NVIDIA NIM, Cloudflare, GitHub Models, OpenAI, LM Studio (on this PC) ... all speak this format.
PRESETS = {
    'OpenRouter (many free models)': 'https://openrouter.ai/api/v1',
    'Groq': 'https://api.groq.com/openai/v1',
    'Mistral': 'https://api.mistral.ai/v1',
    'NVIDIA NIM': 'https://integrate.api.nvidia.com/v1',
    'OpenAI (paid)': 'https://api.openai.com/v1',
    'LM Studio (on this PC)': 'http://localhost:1234/v1',
    'Other (type the address)': '',
}


def list_openai_models(base_url, key=''):
    """Returns [(model_id, looks_like_vision_and_free)] - uses extra info when the provider gives it (OpenRouter)."""
    data = _http(base_url.rstrip('/') + '/models', headers={'Authorization': f'Bearer {key}'} if key else {})
    out = []
    for m in data.get('data', []):
        mid = m.get('id', '')
        arch = m.get('architecture') or {}
        vision = 'image' in (arch.get('input_modalities') or []) or bool(re.search(r'vision|vl|pixtral|llava|gemma-3|scout|maverick|4o|gemini', mid, re.I))
        free = str((m.get('pricing') or {}).get('prompt', '')) in ('0', '0.0') or mid.endswith(':free')
        out.append((mid, vision, free))
    return sorted(out, key=lambda t: (not (t[1] and t[2]), not t[1], t[0]))


def ask_openai_compat(base_url, key, model, image, prompt, max_side=1000, max_tokens=2048):
    url = base_url.rstrip('/') + '/chat/completions'
    body = {'model': model, 'temperature': 0.1, 'max_tokens': max_tokens,
            'messages': [{'role': 'user', 'content': [
                {'type': 'text', 'text': prompt},
                {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + _jpeg_b64(image, max_side)}}]}],
            'response_format': {'type': 'json_object'}}
    headers = {'Authorization': f'Bearer {key}'} if key else {}
    modern_parameters = False
    for attempt in range(4):
        try:
            data = _http(url, body, headers, timeout=300)
            return data['choices'][0]['message']['content']
        except urllib.error.HTTPError as e:
            msg = e.read().decode('utf-8', 'ignore')[:300]
            lowered = msg.lower()
            if e.code == 400 and 'response_format' in body and 'response_format' in lowered:
                body.pop('response_format'); continue
            if (e.code == 400 and not modern_parameters
                    and ('max_tokens' in lowered or 'temperature' in lowered)):
                body['max_completion_tokens'] = body.pop('max_tokens')
                body.pop('temperature', None)
                modern_parameters = True
                continue
            if e.code in (429, 503) and attempt < 3:
                time.sleep(20 * (attempt + 1)); continue
            raise RuntimeError(f'API error {e.code}: {msg}')
        except urllib.error.URLError as e:
            raise RuntimeError(f'Cannot reach {base_url}: {e.reason}')


# ------------------------------------------------------------------ prompt + parsing
def build_prompt(p):
    s = p.get('specs', {})
    facts = ', '.join(f'{k}: {v}' for k, v in s.items() if k not in ('Colour', 'Pattern', 'Finish') and v)
    return (
        f"You are helping list a product on a B2B building-materials marketplace. The photo shows: "
        f"{p.get('title', '').split(' - ')[0]}.\n"
        f"Known facts (do NOT change or contradict): {facts}.\n\n"
        "Describe ONLY what you can actually see in the photo. Never invent or guess: material, price, "
        "waterproof/fireproof/termite claims, certifications, warranty.\n"
        "Reply with JSON only, with exactly these keys:\n"
        '{"colour": "2-4 words, e.g. Walnut Brown, Black Marble with Gold Lines, Sage Green", '
        '"pattern": "e.g. wood grain, marble, crackle texture, solid matte, or empty", '
        '"finish": "matte, glossy or textured - only if clearly visible, else empty", '
        '"features": ["up to 4 short visible features, e.g. Gold inlay strips, Deep black grooves"], '
        '"description": "2-3 plain sentences describing the look and suitable interiors; no unproven claims"}'
    )


def parse_json(text):
    text = re.sub(r'^```(?:json)?|```$', '', text.strip(), flags=re.M).strip()
    m = re.search(r'\{.*\}', text, re.S)
    if not m:
        raise ValueError('AI did not return JSON')
    return json.loads(m.group(0))


def apply_ai(p, d):
    """Write the AI result into the product (title, specs, features, description)."""
    s = p.setdefault('specs', {})
    old = s.get('Colour', '')
    colour = (d.get('colour') or old).strip().title() if d.get('colour') else old
    s['Colour'] = colour
    if d.get('pattern'): s['Pattern'] = str(d['pattern']).strip().capitalize()
    if d.get('finish'): s['Finish'] = str(d['finish']).strip().capitalize()
    # title: swap only the colour part  "... - <colour> (12in x 10ft x 10mm)"
    p['title'] = re.sub(r' - .*? \(', f' - {colour} (', p['title'], count=1)
    feats = list(p.get('features', []))
    for f in d.get('features', []) or []:
        f = str(f).strip()
        if f and f.lower() not in [x.lower() for x in feats]:
            feats.append(f)
    p['features'] = feats[:6]
    desc = str(d.get('description') or '').strip()
    if desc:
        try:
            w, l, t = s['Width(mm)'], s['Length(mm)'], s['Thickness(mm)']
            desc += f" Size: {float(w)/25.4:.0f} inch ({w} mm) wide x {float(l)/304.8:.0f} feet ({l} mm) long x {t} mm thick."
        except (KeyError, ValueError):
            pass
        p['description'] = desc
    p['ai_filled'] = True
    return p


def fill_products(products, base_dir, provider, key=None, model=None, host='http://localhost:11434',
                  on_progress=None, only=None, ask=None, base_url=''):
    """provider: 'gemini' or 'ollama'. Returns list of problems (empty = all fine). `ask` is for testing."""
    import os
    problems = []
    todo = [p for p in products if p.get('include', True) and (not only or p['sku'] in only)]
    if provider == 'gemini' and not ask:
        model = model or gemini_pick_model(key)
    for i, p in enumerate(todo, 1):
        if on_progress: on_progress(i, len(todo), p['sku'])
        try:
            img = os.path.join(base_dir, p['images'][0])
            prompt = build_prompt(p)
            if ask:
                raw = ask(img, prompt)
            elif provider == 'gemini':
                raw = ask_gemini(key, model, img, prompt)
                if i < len(todo): time.sleep(7)          # stay under ~10 requests / minute on the free tier
            elif provider == 'openai':
                raw = ask_openai_compat(base_url, key, model, Image.open(img), prompt, max_side=768)
                if i < len(todo): time.sleep(2)
            else:
                raw = ask_ollama(model, img, prompt, host)
            apply_ai(p, parse_json(raw))
        except Exception as e:
            problems.append(f'{p["sku"]}: {str(e)[:200]}')
    return problems
