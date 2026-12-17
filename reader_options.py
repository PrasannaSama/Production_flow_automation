"""reader_options.py - Defines UI reader mode labels and safe wrapper helpers for reader selection."""

# Human-readable label for the default AI vision-based catalog reader.
SMART_READER_LABEL = 'Smart AI Reader (Default)'
# Human-readable label for the optional faster heuristic/OCR-based reader.
FAST_READER_LABEL = 'Fast Reader (Optional)'
# Ordered list of reader options presented to the user in the UI.
READER_CHOICES = [SMART_READER_LABEL, FAST_READER_LABEL]


def selected_reader(label):
    """Map a UI reader label string to its internal reader mode identifier."""
    # Return 'fast' only when the fast reader label is explicitly chosen.
    if label == FAST_READER_LABEL:
        return 'fast'
    # Default to the smart AI reader for any other or unrecognized label.
    return 'smart'


def call_smart_reader(read_pages, **kwargs):
    """Invoke the smart reader and return (products, notes, error_message) without falling back."""
    try:
        # Execute the provided reader callable with all forwarded keyword arguments.
        products, notes = read_pages(**kwargs)
        # Signal success with no error message.
        return products, notes, None
    except Exception as exc:
        # Capture any failure as a string so callers can surface the error explicitly.
        return [], [], str(exc)
