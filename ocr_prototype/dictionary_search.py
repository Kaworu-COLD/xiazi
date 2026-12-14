"""Indexed lexical search with script aliases and explicit entry-kind filtering."""
import ctypes
from functools import lru_cache
import os
import re
import unicodedata


def _script_converter():
    if os.name == 'nt':
        mapper = ctypes.WinDLL('kernel32', use_last_error=True).LCMapStringEx
        mapper.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_int,
                          ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t]
        mapper.restype = ctypes.c_int

        def convert(text):
            size = mapper('zh-CN', 0x02000000, text, -1, None, 0, None, None, 0)
            if not size:
                raise OSError(ctypes.get_last_error(), 'Chinese search normalization failed')
            buffer = ctypes.create_unicode_buffer(size)
            if not mapper('zh-CN', 0x02000000, text, -1, buffer, size, None, None, 0):
                raise OSError(ctypes.get_last_error(), 'Chinese search normalization failed')
            return buffer.value

        return convert, 'windows_simplified_chinese'
    try:
        from opencc import OpenCC
        return OpenCC('t2s').convert, 'opencc_t2s'
    except ImportError:
        return lambda text: text, 'original_script_only'


_convert, SCRIPT_MODE = _script_converter()


@lru_cache(maxsize=32768)
def normalize(text):
    text = unicodedata.normalize('NFC', text).casefold()
    return re.sub(r'\s+', ' ', _convert(text)).strip() if text else ''


def lexical_query(text):
    text = normalize(text)
    if re.fullmatch(r'(?:u\+[0-9a-f]{4,6}\s*)+', text):
        return ' '.join(re.findall(r'u\+[0-9a-f]{4,6}', text))
    compact = re.sub(r'\s+', '', text)
    if compact and all(0x17000 <= ord(char) <= 0x187FF or 0x18D00 <= ord(char) <= 0x18D7F for char in compact):
        return compact
    return text


class DictionarySearch:
    def __init__(self, records):
        self.entries = []
        for record in records:
            sources = [str(value) for source in record['source_records'] for value in source.values()]
            meanings = [normalize(item['text']) for item in record['definitions']]
            categories = record.get('gloss_categories', []) + [part for d in record['definitions'] for part in d.get('part', [])]
            text = normalize(record['text'])
            code = normalize(record['unicode'])
            pronunciations = [normalize(value) for value in record['pronunciations']]
            haystack = normalize(' '.join([record['text'], record['unicode'], *record['pronunciations'],
                                            *(item['text'] for item in record['definitions']), *categories, *sources]))
            self.entries.append((record, text, code, meanings, pronunciations, haystack))

    def find(self, query, kind):
        needle = lexical_query(query)
        matches = []
        counts = {'character': 0, 'word': 0}
        for record, text, code, meanings, pronunciations, haystack in self.entries:
            if needle not in haystack:
                continue
            counts[record['kind']] += 1
            if kind != 'all' and record['kind'] != kind:
                continue
            exact = needle in {text, code}
            exact_meaning = any(needle == meaning.strip('。.;； ') for meaning in meanings)
            meaning_match = any(needle in meaning for meaning in meanings)
            lexical_match = needle in text or needle in code or any(needle in value for value in pronunciations)
            rank = 0 if exact else 1 if exact_meaning else 2 if meaning_match or lexical_match else 3
            matches.append((rank, record))
        matches.sort(key=lambda pair: (pair[0], pair[1]['kind'], pair[1]['text']))
        return [record for _, record in matches], counts
