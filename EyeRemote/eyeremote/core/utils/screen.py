from screeninfo import get_monitors


def get_screen_size():
    m = get_monitors()[0]
    return m.width, m.height


def get_pixels_per_cm() -> float:
    """
    Return pixels per cm based on actual monitor physical width.
    Falls back to 96 DPI assumption if physical size unavailable.
    """
    try:
        m = get_monitors()[0]
        if m.width_mm and m.width_mm > 0:
            px_per_cm = m.width / (m.width_mm / 10)
            if 20 < px_per_cm < 300:  # sanity check
                return px_per_cm
    except Exception:
        pass
    return 96 / 2.54  # fallback: 96 DPI standard
