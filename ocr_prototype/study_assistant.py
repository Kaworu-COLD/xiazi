"""Retrieve editorial study passages and check the model's citation contract.

Exact excerpt checks establish provenance, not historical or semantic correctness.
No generated reply is added to this library or used as OCR training data.
"""

import math
import re

STUDY_ENTITIES = {
    '凉州碑': ('凉州碑', '凉州西夏碑', '西夏碑', '凉州重修护国寺感应塔碑'),
    '西夏陵': ('西夏陵', '西夏王陵'),
}


def study_terms(text):
    text = text.lower()
    # Preserve proper names before removing general words such as "西夏".
    entities = {name for name, aliases in STUDY_ENTITIES.items()
                if any(alias in text for alias in aliases)}
    for old, new in (
        ('西夏文字', '文字'), ('西夏文', '文字'), ('西夏国', '西夏'),
        ('建国', '建立'), ('成立', '建立'), ('创立', '建立'),
        ('首都', '兴庆府'), ('都城', '兴庆府'), ('建都', '兴庆府'),
        ('发明', '创制'), ('创造', '创制'), ('创始人', '李元昊'),
        ('灭国', '灭亡'), ('消失', '灭亡'), ('发音', '读音'),
    ):
        text = text.replace(old, new)
    for filler in ('请问', '可以', '给我', '帮我', '告诉我', '介绍一下', '讲一讲',
                   '讲一个', '讲个', '小故事', '故事', '关于', '有关', '西夏',
                   '历史', '请', '一下', '一个', '一些', '什么', '怎样', '如何',
                   '哪里', '哪个', '时候', '为何', '为什么', '的', '了', '吗', '呢'):
        text = text.replace(filler, ' ')
    result = entities
    for chunk in re.findall(r'[\u3400-\u9fff]+|[a-z]+|\d+', text):
        if re.fullmatch(r'[\u3400-\u9fff]+', chunk):
            result.update(chunk[i:i + 2] for i in range(len(chunk) - 1))
        else:
            result.add(chunk)
    return result


class StudyEvidence:
    def __init__(self, library):
        self.library = library
        self.sources = {row['id']: row for row in library['sources']}
        self.article_ids = {row['id'] for row in library['articles']}
        self.passages = []
        for article in library['articles']:
            for section in article['sections']:
                self._add(article['id'], article['title'], section['heading'], section['text'],
                          section['source_ids'], article.get('category'), article.get('kind'))
        for event in library.get('events', []):
            self._add('events-timeline', '西夏历史与文字时间线', event['title'],
                      event['date'] + '：' + event['title'] + '。' + event['text'],
                      event['source_ids'], 'events', '时间线整理')
        self.frequency = {}
        for row in self.passages:
            for term in row['_terms']:
                self.frequency[term] = self.frequency.get(term, 0) + 1

    def _add(self, article_id, title, heading, text, source_ids, category, kind):
        citations = [self.sources[key] for key in source_ids if key in self.sources]
        if not citations:
            return
        self.passages.append(dict(article_id=article_id, title=title, heading=heading, text=text,
            article_url='/study#article=' + article_id, citations=citations,
            category=category, kind=kind, _terms=study_terms(title + heading + text),
            _title_terms=study_terms(title + heading)))

    def retrieve(self, payload):
        question = payload.get('question')
        if not isinstance(question, str) or not 2 <= len(question.strip()) <= 300:
            raise ValueError('请输入2至300字的问题。')
        question = question.strip()
        mode = payload.get('mode', 'qa')
        if mode not in ('qa', 'story'):
            raise ValueError('请选择历史问答或史实故事。')
        previous = payload.get('previous_questions', [])
        if (not isinstance(previous, list) or len(previous) > 3
                or any(not isinstance(row, str) or not 2 <= len(row.strip()) <= 300 for row in previous)):
            raise ValueError('最多携带最近3个问题，每个2至300字。')
        article_id = payload.get('article_id')
        if article_id is not None and (not isinstance(article_id, str) or article_id not in self.article_ids):
            raise ValueError('当前文章不存在，请重新选择。')
        wanted = study_terms(question)
        generic = not wanted or wanted <= study_terms('介绍概况时间线')
        # Resolve short follow-ups by previous QUESTIONS only. Generated answers
        # and user-supplied claims are never treated as historical evidence.
        followup = bool(previous) and (len(wanted) < 3 or bool(re.search(
            r'它|这本|这个|那时|后来|继续|再讲|再说|为什么|有何|有什么', question)))
        context_terms = study_terms(' '.join(previous[-2:])) if followup else set()
        ranked = []
        for position, row in enumerate(self.passages):
            overlap = wanted & row['_terms']
            inherited = context_terms & row['_terms']
            contextual = row['article_id'] == article_id
            if not (overlap or inherited or contextual or generic):
                continue
            weight = lambda term: 1 + math.log((len(self.passages) + 1) / (self.frequency[term] + 1))
            score = sum(weight(term) * (2 if term in row['_title_terms'] else 1) for term in overlap)
            score += .65 * sum(weight(term) for term in inherited)
            score += 10 if contextual else 0
            if generic:
                score += 6 if row['article_id'] == ('story-primer' if mode == 'story' else 'history-overview') else 0
            if mode == 'story' and row['category'] == 'stories':
                score += 1.5
            # A lone very common bigram is not enough to answer a specific query.
            if not (generic or contextual or inherited) and (not overlap or
                    (len(wanted) >= 4 and len(overlap) < 2
                     and not overlap.intersection(STUDY_ENTITIES))):
                continue
            ranked.append((score, -position, row))
        ranked.sort(key=lambda item: item[:2], reverse=True)
        excerpts, per_article, seen = [], {}, set()
        for _, _, row in ranked:
            if row['text'] in seen or per_article.get(row['article_id'], 0) >= 2:
                continue
            seen.add(row['text'])
            per_article[row['article_id']] = per_article.get(row['article_id'], 0) + 1
            excerpts.append(dict({key: value for key, value in row.items() if not key.startswith('_')},
                                 id='S' + str(len(excerpts) + 1)))
            if len(excerpts) >= 6:
                break
        return dict(question=question, mode=mode, article_id=article_id, excerpts=excerpts,
                    previous_questions=[row.strip() for row in previous],
                    library_revision=self.library['revision'], expert_reviewed=False,
                    evidence_scope='local_editorial_passages_with_source_links',
                    live_source_lookup=False, automatically_used_for_training=False)


def checked_paragraphs(response, excerpts, cited):
    """Fail closed on invented citations, quotes, URLs and unsupported year numbers."""
    rows = response.get('paragraphs')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 5:
        return None
    by_id = {row['id']: row for row in excerpts}
    checked, used = [], set()
    for row in rows:
        if not isinstance(row, dict):
            return None
        text, refs, quotes = row.get('text'), row.get('evidence_ids'), row.get('quotes')
        if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 650
                or not isinstance(refs, list) or not refs
                or any(not isinstance(key, str) or key not in cited for key in refs)
                or len(set(refs)) != len(refs)
                or not isinstance(quotes, list) or len(quotes) != len(refs)):
            return None
        quoted = set()
        for quote in quotes:
            if not isinstance(quote, dict):
                return None
            key, original = quote.get('evidence_id'), quote.get('text')
            if (not isinstance(key, str) or key not in refs or key in quoted
                    or not isinstance(original, str) or not 6 <= len(original) <= 250
                    or original not in by_id[key]['text']):
                return None
            quoted.add(key)
        if quoted != set(refs):
            return None
        evidence_text = ' '.join(by_id[key]['text'] for key in refs)
        if (not set(re.findall(r'\d{3,4}', text)) <= set(re.findall(r'\d{3,4}', evidence_text))
                or any(key not in refs for key in re.findall(r'\[(S\d+)\]', text))
                or re.search(r'https?://|www\.', text, re.IGNORECASE)):
            return None
        used.update(refs)
        checked.append(dict(text=text.strip(), evidence_ids=refs, quotes=quotes))
    return checked if used == set(cited) else None
