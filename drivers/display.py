from PIL import Image, ImageDraw, ImageFont

try:
    import st7789
    HAS_HW = True
except ImportError:
    HAS_HW = False

_FONT = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
_FONT_BOLD = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'

# Colours per state / incident category
STATUS_COLORS = {
    'security': (255, 30,  0),    # red        – compromise / CVE
    'root':     (255, 90,  0),    # orange-red – root system errors
    'agent':    (255, 150, 0),    # orange     – remote agents
    'infra':    (200, 180, 0),    # yellow     – other infrastructure
    'ok':       (0,   220, 80),   # green      – all fine
    'idle':     (40,  40,  180),  # blue       – no presence
    'boot':     (80,  100, 255),  # light blue – boot
    'offline':  (160, 40,  220),  # purple     – Sentinel unreachable
    # backward compatibility
    'warning':  (200, 180, 0),
    'critical': (255, 30,  0),
}

_CATEGORY_LABELS = {
    'security': 'SEC',
    'root':     'ROOT',
    'agent':    'AGT',
    'infra':    'INFRA',
    'offline':  'OFFLINE',
}


def _font(size: int):
    try:
        return ImageFont.truetype(_FONT, size)
    except Exception:
        return ImageFont.load_default()


def _font_bold(size: int):
    try:
        return ImageFont.truetype(_FONT_BOLD, size)
    except Exception:
        return _font(size)


# ------------------------------------------------------------------
# Hardware class

class Display:
    def __init__(self, cfg: dict):
        if not HAS_HW:
            raise RuntimeError('st7789 not installed')
        self._disp = st7789.ST7789(
            height=cfg.get('height', 240),
            width=cfg.get('width', 320),
            rotation=cfg.get('rotation', 0),
            port=0,
            cs=cfg['cs_pin'],
            dc=cfg['dc_pin'],
            backlight=cfg['backlight_pin'],
            rst=cfg['reset_pin'],
            spi_speed_hz=40_000_000,
        )
        self._disp.begin()

    def show(self, image: Image.Image):
        self._disp.display(image)

    def off(self):
        self._disp.set_backlight(0)

    def on(self):
        self._disp.set_backlight(1)


# ------------------------------------------------------------------
# Drawing functions

def draw_eyes(status: str, blink: bool = False,
              width: int = 320, height: int = 240) -> Image.Image:
    """Eyes expressing the state. Expression depends on the category severity."""
    img = Image.new('RGB', (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    color = STATUS_COLORS.get(status, (200, 200, 200))

    cx1 = width // 3
    cx2 = 2 * width // 3
    cy = height // 2
    ew, eh = 88, 60

    # Angry expression for security and root
    angry = status in ('security', 'root', 'critical')
    # Squinting expression for agent and infra
    squint = status in ('agent', 'infra', 'warning')

    for cx in (cx1, cx2):
        if blink:
            draw.ellipse([cx - ew//2, cy - 3, cx + ew//2, cy + 3], fill=color)
            continue

        # Iris
        draw.ellipse([cx-ew//2, cy-eh//2, cx+ew//2, cy+eh//2], fill=color)

        # Squint – black mask over the upper part
        if squint:
            draw.rectangle([cx-ew//2-1, cy-eh//2-1, cx+ew//2+1, cy-10], fill=(0, 0, 0))

        # Pupil
        draw.ellipse([cx-16, cy-16, cx+16, cy+16], fill=(0, 0, 0))

        # Highlight (not for squint/idle)
        if not squint and status not in ('idle',):
            draw.ellipse([cx-9, cy-eh//4, cx-3, cy-eh//4+8], fill=(255, 255, 255))

        # Angry eyebrows
        if angry:
            by = cy - eh//2 - 8
            if cx == cx1:
                draw.line([cx-ew//2, by+12, cx+ew//4, by+2], fill=color, width=5)
            else:
                draw.line([cx-ew//4, by+2, cx+ew//2, by+12], fill=color, width=5)

    return img


def draw_incidents(issues: list, status: str,
                   width: int = 320, height: int = 240) -> Image.Image:
    """
    List of active incidents with coloured categories.
    issues: list of dicts from SentinelAPI (each has '_category')
    """
    img = Image.new('RGBA', (width, height), (8, 8, 18, 255))
    draw = ImageDraw.Draw(img)
    f_title = _font_bold(17)
    f_body  = _font(14)
    f_small = _font(12)

    hdr_color = STATUS_COLORS.get(status, (200, 200, 200))

    if not issues:
        # All fine
        draw.text((width//2, height//2 - 20), '✓', font=_font_bold(48),
                  fill=(0, 220, 80), anchor='mm')
        draw.text((width//2, height//2 + 32), 'Žádné incidenty', font=f_title,
                  fill=(0, 180, 60), anchor='mm')
        return img

    # Header with category counts
    from collections import Counter
    cats = Counter(i.get('_category', 'infra') for i in issues)

    draw.text((10, 7), 'INCIDENTY', font=f_title, fill=hdr_color)

    # Counters on the right
    x = width - 10
    for cat in ('security', 'root', 'agent', 'infra'):
        n = cats.get(cat, 0)
        if n == 0:
            continue
        label = f'{_CATEGORY_LABELS[cat]}:{n}'
        col = STATUS_COLORS[cat]
        bbox = draw.textbbox((0, 0), label, font=f_small)
        tw = bbox[2] - bbox[0]
        x -= tw + 6
        draw.rounded_rectangle([x-2, 4, x+tw+2, 20], radius=3,
                                fill=(*col, 60), outline=col)
        draw.text((x, 5), label, font=f_small, fill=col)

    draw.line([0, 26, width, 26], fill=(50, 50, 80), width=1)

    # Sort: security > root > agent > infra, then by last_seen desc
    _pri = {'security': 4, 'root': 3, 'agent': 2, 'infra': 1}
    sorted_issues = sorted(issues,
                           key=lambda i: _pri.get(i.get('_category', 'infra'), 1),
                           reverse=True)

    row_h = 30
    max_rows = (height - 30) // row_h
    for idx, issue in enumerate(sorted_issues[:max_rows]):
        y = 30 + idx * row_h
        cat = issue.get('_category', 'infra')
        col = STATUS_COLORS[cat]
        badge = _CATEGORY_LABELS.get(cat, '?')

        # Coloured category square
        draw.rounded_rectangle([6, y+5, 6+36, y+22], radius=3,
                                fill=(*col, 80), outline=col)
        draw.text((7, y+6), badge, font=f_small, fill=col)

        # Host
        host = (issue.get('host') or '?')[:14]
        draw.text((50, y+4), host, font=f_body, fill=(210, 210, 210))

        # Shortened description from last_line
        line = (issue.get('last_line') or '').strip()[:32]
        draw.text((50, y+18), line, font=f_small, fill=(120, 120, 140))

        # Separator
        if idx < min(len(sorted_issues), max_rows) - 1:
            draw.line([6, y+row_h-1, width-6, y+row_h-1],
                      fill=(30, 30, 50), width=1)

    # If there are more incidents than fit
    hidden = len(issues) - max_rows
    if hidden > 0:
        draw.text((width - 5, height - 2),
                  f'+{hidden} dalších', font=f_small,
                  fill=(100, 100, 120), anchor='rs')

    return img.convert('RGB')


def draw_new_incident(issue: dict, countdown: int = 0,
                      width: int = 320, height: int = 240) -> Image.Image:
    """Fullscreen notification for a new incident."""
    cat = issue.get('_category', 'infra')
    col = STATUS_COLORS.get(cat, (200, 200, 200))
    host = issue.get('host', '?')
    line = (issue.get('last_line') or '').strip()

    img = Image.new('RGBA', (width, height), (0, 0, 0, 255))
    draw = ImageDraw.Draw(img)

    # Coloured bar at the top (semi-transparent)
    hdr_bg = Image.new('RGBA', (width, 36), (*col, 50))
    img.alpha_composite(hdr_bg)
    draw.line([0, 36, width, 36], fill=col, width=2)

    # Category heading
    cat_label = {'security': '⚠ SECURITY', 'root': '⚠ ROOT',
                 'agent': '! AGENT', 'infra': '! INFRA'}.get(cat, '! INCIDENT')
    draw.text((width//2, 18), cat_label, font=_font_bold(20),
              fill=col, anchor='mm')

    # Coloured bar on the left
    draw.rectangle([0, 38, 4, height], fill=col)

    # Hostname
    draw.text((14, 46), 'HOST', font=_font(11), fill=(100, 100, 120))
    draw.text((14, 60), host[:28], font=_font_bold(18), fill=(230, 230, 230))

    # Description (wrapped to 2 lines)
    draw.line([8, 86, width-8, 86], fill=(40, 40, 60), width=1)
    draw.text((14, 92), 'POPIS', font=_font(11), fill=(100, 100, 120))

    max_chars = 36
    words = line.split()
    rows = ['']
    for w in words:
        if len(rows[-1]) + len(w) + 1 <= max_chars:
            rows[-1] = (rows[-1] + ' ' + w).strip()
        else:
            if len(rows) < 3:
                rows.append(w)
            else:
                rows[-1] = rows[-1][:max_chars-1] + '…'
                break
    for i, row in enumerate(rows[:3]):
        draw.text((14, 106 + i * 20), row, font=_font(15), fill=(200, 200, 200))

    # Time / countdown
    draw.line([8, height-26, width-8, height-26], fill=(40, 40, 60), width=1)
    ts = issue.get('last_seen', '')[:16]
    draw.text((14, height-18), ts, font=_font(12), fill=(80, 80, 100))
    if countdown > 0:
        draw.text((width-10, height-18), f'[{countdown}s]',
                  font=_font(12), fill=(80, 80, 100), anchor='rs')

    return img.convert('RGB')


def draw_metrics(m: dict, width: int = 320, height: int = 240) -> Image.Image:
    """System metrics from chat_service /api/metrics."""
    img = Image.new('RGB', (width, height), (8, 8, 18))
    draw = ImageDraw.Draw(img)
    f_title = _font_bold(17)
    f_body  = _font(15)
    f_small = _font(12)

    draw.text((10, 7), 'METRIKY', font=f_title, fill=(100, 180, 255))
    draw.line([0, 26, width, 26], fill=(50, 50, 80), width=1)

    cpu = m.get('cpu_load', 'N/A')
    ram = m.get('ram_usage', 'N/A')
    disk = m.get('disk', 'N/A')
    uptime = str(m.get('uptime_seconds', 0))
    ai_req = m.get('ai', {}).get('requests_total', '?')
    ai_lat = m.get('ai', {}).get('avg_latency_str', '?')

    rows = [
        ('CPU', str(cpu)),
        ('RAM', str(ram)),
        ('Disk', str(disk)),
        ('AI req', str(ai_req)),
        ('AI latency', str(ai_lat)),
    ]
    for i, (label, val) in enumerate(rows):
        y = 34 + i * 38
        draw.text((10, y), label, font=f_small, fill=(140, 140, 170))
        draw.text((110, y), val[:24], font=f_body, fill=(220, 220, 220))
        draw.line([6, y+33, width-6, y+33], fill=(20, 20, 40), width=1)

    return img


def draw_info(lux: float, presence: bool, ip: str,
              width: int = 320, height: int = 240) -> Image.Image:
    """Local system info (IP, light, presence)."""
    img = Image.new('RGB', (width, height), (8, 8, 18))
    draw = ImageDraw.Draw(img)
    f_title = _font_bold(17)
    f_body  = _font(15)
    f_small = _font(12)

    draw.text((10, 7), 'INFO', font=f_title, fill=(100, 180, 255))
    draw.line([0, 26, width, 26], fill=(50, 50, 80), width=1)

    rows = [
        ('IP adresa', ip),
        ('Světlo', f'{lux:.0f} lux'),
        ('Přítomnost', 'ANO' if presence else 'NE'),
    ]
    for i, (label, val) in enumerate(rows):
        y = 50 + i * 52
        draw.text((10, y), label, font=f_small, fill=(140, 140, 170))
        draw.text((10, y+18), val, font=f_body, fill=(220, 220, 220))

    return img
