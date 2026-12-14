"""Normalize dictionary use without overwriting source evidence or model inputs."""
from collections import Counter, defaultdict
import copy
import json
import re
import unicodedata

VERSION = 'dictionary-quality-v1'
UNKNOWN = {'?', '？', '（無資料）', '(無資料)', '（无资料）', '(无资料)',
           '暂无释义', '待补充', '待填写', 'TODO', 'TBD'}


def text_of(definition):
    return definition.get('text') or definition.get('shiyi') or definition.get('gloss') or ''


def normalized(text):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', text)).strip()


def unresolved_reason(definition):
    text = normalized(text_of(definition))
    if not text:
        return 'category_only' if definition.get('part') else 'empty_gloss'
    if text in UNKNOWN or re.search(r'[?？]{2,}|\ufffd', text) or re.fullmatch(r'[?？\s]+', text):
        return 'unknown_source_text'
    return None


def definition_key(definition):
    fields = {key: value for key, value in definition.items()
              if key not in {'source_record_id', 'source_record_ids'}}
    for key in ['text', 'shiyi', 'gloss']:
        if isinstance(fields.get(key), str):
            fields[key] = normalized(fields[key])
    return json.dumps(fields, sort_keys=True, ensure_ascii=False)


def clean_dictionary(dataset):
    """Return an idempotent use copy, per-entry changes and a machine report."""
    cleaned = copy.deepcopy(dataset)
    entries = cleaned['characters'] + cleaned['words']
    collisions = Counter((s.get('source_id'), s['record_id']) for r in entries for s in r['source_records'])
    changes = []
    stats = Counter()
    for kind, rows in [('character', cleaned['characters']), ('word', cleaned['words'])]:
        for entry in rows:
            identity = entry.get('unicode') or entry['record_id']
            record = {'kind': kind, 'key': identity, 'text': entry.get('character') or entry.get('tangut_text'),
                      'merged_definitions': [], 'unresolved_definitions': [], 'source_id_changes': []}
            for source in entry['source_records']:
                if collisions[(source.get('source_id'), source['record_id'])] > 1:
                    replacement = source.get('source_record_id')
                    if not replacement or replacement == source['record_id']:
                        raise ValueError('Colliding source identity has no distinct canonical identity.')
                    record['source_id_changes'].append({'before': source['record_id'], 'after': replacement})
                    source['legacy_record_id'] = source['record_id']
                    source['record_id'] = replacement
                    stats['source_record_ids_corrected'] += 1
            definitions = []
            by_value = {}
            unresolved = copy.deepcopy(entry.get('incomplete_definitions', []))
            categories = list(entry.get('gloss_categories', []))
            for definition in entry.get('definitions') or []:
                for category in definition.get('part') or []:
                    if category not in categories:
                        categories.append(category)
                reason = unresolved_reason(definition)
                if reason:
                    item = {'reason': reason, 'original': definition}
                    unresolved.append(item)
                    record['unresolved_definitions'].append(item)
                    stats['incomplete_fields_separated'] += 1
                    continue
                key = definition_key(definition)
                if key not in by_value:
                    by_value[key] = definition
                    definitions.append(definition)
                else:
                    kept = by_value[key]
                    sources = list(kept.get('source_record_ids') or [kept['source_record_id']])
                    for source_id in definition.get('source_record_ids') or [definition['source_record_id']]:
                        if source_id not in sources:
                            sources.append(source_id)
                    if len(sources) > 1:
                        kept['source_record_ids'] = sources
                    record['merged_definitions'].append(copy.deepcopy(definition))
                    stats['redundant_definition_fields_merged'] += 1
            entry['definitions'] = definitions
            if unresolved:
                entry['incomplete_definitions'] = unresolved
                entry['gloss_categories'] = categories
                entry['quality_status'] = 'has_incomplete_source_fields' if definitions else 'specific_gloss_pending'
                entry['text_export_eligible'] = bool(definitions)
                entry['quality_notes_zh'] = (['部分来源释义不完整，待核对。'] if definitions else
                                            ['仅有分类：' + '、'.join(categories) + '；具体释义待补。'] if categories else
                                            ['具体释义待补。'])
                stats['entries_with_incomplete_fields'] += 1
                stats['entries_without_specific_gloss'] += not bool(definitions)
            if any(record[name] for name in ['merged_definitions', 'unresolved_definitions', 'source_id_changes']):
                changes.append(record)
                stats['entries_with_merged_definitions'] += bool(record['merged_definitions'])
    all_ids = [(s.get('source_id'), s['record_id']) for r in entries for s in r['source_records']]
    if len(all_ids) != len(set(all_ids)):
        raise ValueError('Source IDs remain ambiguous after normalization.')
    if cleaned['counts'] != dataset['counts']:
        raise ValueError('Quality normalization changed lexical counts.')
    for row in entries:
        keys = [definition_key(d) for d in row['definitions']]
        if len(keys) != len(set(keys)) or any(unresolved_reason(d) for d in row['definitions']):
            raise ValueError('Active definitions contain duplicates or unresolved text.')
        available = {s.get('source_record_id', s['record_id']) for s in row['source_records']}
        for definition in row['definitions']:
            if not set(definition.get('source_record_ids') or [definition['source_record_id']]) <= available:
                raise ValueError('Definition lost its source reference.')
    report = {'version': VERSION, 'counts': cleaned['counts'], 'changes': dict(stats),
              'duplicate_lexical_entries_removed': 0, 'invented_definitions': 0,
              'source_records_removed': 0, 'expert_review_implied': False,
              'training_approval_granted': False}
    return cleaned, changes, report
