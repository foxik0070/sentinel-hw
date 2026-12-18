"""Translation key consistency (no browser, no hardware imports)."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*p):
    with open(os.path.join(ROOT, *p), encoding='utf-8') as f:
        return f.read()


def _keys(lang):
    src = _read('static', 'i18n.js')
    m = re.search(r'^  %s: \{\n(.*?)^  \},' % lang, src, re.S | re.M)
    assert m, lang
    return re.findall(r"^    (\w+): '", m.group(1), re.M)


def test_same_keys_in_both_languages():
    cs, en = _keys('cs'), _keys('en')
    assert cs and set(cs) == set(en)
    assert len(cs) == len(set(cs)) and len(en) == len(set(en))


def test_used_keys_exist():
    keys = set(_keys('en'))
    js = _read('static', 'script.js')
    html = _read('templates', 'index.html') + _read('templates', 'login.html')
    used = set(re.findall(r"\btr\('(\w+)'", js))
    used |= set(re.findall(r'data-i18n(?:-\w+)?="(\w+)"', html + js))
    used |= set(re.findall(r"\b(?:lk|dmode_\w+)\s*:\s*'(\w+)'", js))
    used |= set(re.findall(r"'(dmode_\w+)'", js))
    assert used
    assert not (used - keys), sorted(used - keys)
