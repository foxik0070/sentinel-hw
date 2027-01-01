"""Texts of the display and of the voice (device.language: cs or en). The web page has its own in static/i18n.js."""

TEXTS = {
    'cs': {
        'no_data': 'zatím žádná data', 'data_age': 'data stará {age}', 'no_connection': 'Bez spojení',
        'no_connection_line': 'bez spojení, {stale}', 'no_incidents': 'Žádné incidenty', 'incidents': 'INCIDENTY',
        'more': '+{n} dalších', 'description': 'POPIS', 'metrics': 'METRIKY', 'ip': 'IP adresa', 'light': 'Světlo',
        'presence': 'Přítomnost', 'yes': 'ANO', 'no': 'NE',
        'say_incident': 'Nový incident: {cat} na {host}', 'unknown_host': 'neznámý', 'say_mode': 'Režim: {mode}',
        'say_lost': 'Spojení se Sentinelem ztraceno', 'say_back': 'Spojení se Sentinelem obnoveno',
        'modes': ('oči', 'incidenty', 'metriky', 'info'),
    },
    'en': {
        'no_data': 'no data yet', 'data_age': 'data {age} old', 'no_connection': 'No connection',
        'no_connection_line': 'no connection, {stale}', 'no_incidents': 'No incidents', 'incidents': 'INCIDENTS',
        'more': '+{n} more', 'description': 'DESCRIPTION', 'metrics': 'METRICS', 'ip': 'IP address', 'light': 'Light',
        'presence': 'Presence', 'yes': 'YES', 'no': 'NO',
        'say_incident': 'New incident: {cat} on {host}', 'unknown_host': 'unknown', 'say_mode': 'Mode: {mode}',
        'say_lost': 'Connection to Sentinel lost', 'say_back': 'Connection to Sentinel restored',
        'modes': ('eyes', 'incidents', 'metrics', 'info'),
    },
}


def texts(language) -> dict:
    return TEXTS.get(language, TEXTS['cs'])
