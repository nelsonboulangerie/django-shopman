"""
Color space: OKLCH (Lightness, Chroma, Hue)

Math from Björn Ottosson's paper: https://bottosson.github.io/posts/oklab/
"""

from __future__ import annotations

import math

# ── sRGB ↔ Linear sRGB ──────────────────────────────────────────────

def _linear_to_srgb(c: float) -> float:
    """Linear sRGB to sRGB component (0-1)."""
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


# ── Linear sRGB ↔ OKLab ─────────────────────────────────────────────

def _oklab_to_linear_srgb(L: float, a: float, b: float) -> tuple[float, float, float]:
    """OKLab to linear sRGB via LMS intermediate."""
    l_c = L + 0.3963377774 * a + 0.2158037573 * b
    m_c = L - 0.1055613458 * a - 0.0638541728 * b
    s_c = L - 0.0894841775 * a - 1.2914855480 * b

    l_ = l_c ** 3
    m_ = m_c ** 3
    s_ = s_c ** 3

    r = +4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_
    g = -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_
    b_val = -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_
    return r, g, b_val


# ── OKLab ↔ OKLCH ───────────────────────────────────────────────────

def _oklch_to_oklab(L: float, C: float, H: float) -> tuple[float, float, float]:
    """OKLCH to OKLab (rectangular form)."""
    h_rad = math.radians(H)
    a = C * math.cos(h_rad)
    b = C * math.sin(h_rad)
    return L, a, b


# ── Public API: hex ↔ OKLCH ──────────────────────────────────────────

def oklch_to_hex(L: float, C: float, H: float) -> str:
    """Convert OKLCH to hex (#rrggbb), with gamut clamping."""
    L_ok, a, b = _oklch_to_oklab(L, C, H)
    r, g, b_val = _oklab_to_linear_srgb(L_ok, a, b)

    # Gamut clamping: reduce chroma until in sRGB [0, 1]
    attempts = 0
    c = C
    while (r < -0.001 or r > 1.001 or g < -0.001 or g > 1.001 or b_val < -0.001 or b_val > 1.001) and attempts < 20:
        c *= 0.95
        L_ok, a, b = _oklch_to_oklab(L, c, H)
        r, g, b_val = _oklab_to_linear_srgb(L_ok, a, b)
        attempts += 1

    r = max(0.0, min(1.0, r))
    g = max(0.0, min(1.0, g))
    b_val = max(0.0, min(1.0, b_val))

    r_int = round(_linear_to_srgb(r) * 255)
    g_int = round(_linear_to_srgb(g) * 255)
    b_int = round(_linear_to_srgb(b_val) * 255)
    return f"#{r_int:02x}{g_int:02x}{b_int:02x}"
