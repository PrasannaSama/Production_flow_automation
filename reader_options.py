SMART_READER_LABEL = 'Smart AI Reader (Default)'
FAST_READER_LABEL = 'Fast Reader (Optional)'
READER_CHOICES = [SMART_READER_LABEL, FAST_READER_LABEL]


def selected_reader(label):
    if label == FAST_READER_LABEL:
        return 'fast'
    return 'smart'


def call_smart_reader(read_pages, **kwargs):
    """Return products, notes, and an explicit error without selecting another reader."""
    try:
        products, notes = read_pages(**kwargs)
        return products, notes, None
    except Exception as exc:
        return [], [], str(exc)
