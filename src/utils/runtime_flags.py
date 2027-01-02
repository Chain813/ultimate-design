"""Global runtime flags consumed across engines."""


def is_demo_mode() -> bool:
    """Offline demo mode has been permanently removed; always returns False."""
    return False
