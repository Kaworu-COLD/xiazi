"""Offline extractive evidence lookup, not generative historical answers."""

import re


def terms(text):
    text = text.lower()
    text = text.replace("都城", "定都").replace("建国", "建立")
    for phrase in ("请问", "告诉我", "介绍一下", "是什么", "为什么", "哪一年", "什么时候", "在哪里", "什么", "怎样", "如何", "请", "的", "了", "吗", "？", "?"):
        text = text.replace(phrase, " ")
    chunks = re.findall(r"[\u3400-\u9fff]+|[a-z]+|\d+", text)
    result = set()
    for chunk in chunks:
        result.update(chunk[i:i + 2] for i in range(len(chunk) - 1)) if re.fullmatch(r"[\u3400-\u9fff]+", chunk) else result.add(chunk)
    return result


class EvidenceQA:
    def __init__(self, lesson):
        self.library = lesson["knowledge_library"]
        self.sources = {item["id"]: item for item in self.library["sources"]}

    def ask(self, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("question"), str):
            raise ValueError("question must be text.")
        question = payload["question"].strip()
        if not 2 <= len(question) <= 200:
            raise ValueError("question must contain 2 to 200 characters.")
        query = question.replace("建国", "建立").replace("建都", "兴庆府")
        wanted = terms(query)
        numbers = set(re.findall(r"\d+", query))
        passages = []
        for article in self.library["articles"]:
            for section in article["sections"]:
                text = section["text"]
                overlap = wanted & terms(text + section["heading"])
                coverage = len(overlap) / max(1, len(wanted))
                if (coverage >= .48 and len(overlap) >= min(2, len(wanted)) and wanted
                        and all(number in text for number in numbers)):
                    passages.append((coverage, len(overlap), article, section))
        passages.sort(key=lambda row: (row[0], row[1]), reverse=True)
        excerpts, seen = [], set()
        for _, _, article, section in passages:
            if section["text"] in seen:
                continue
            seen.add(section["text"])
            excerpts.append({"article_id": article["id"], "title": article["title"],
                             "heading": section["heading"], "text": section["text"],
                             "article_url": "/study#article=" + article["id"],
                             "citations": [self.sources[key] for key in section["source_ids"]]})
            if len(excerpts) == 3:
                break
        return {"status": "evidence_found" if excerpts else "insufficient_evidence",
                "question": question, "answer_mode": "extractive_not_generative",
                "message": "以下为相关资料摘录，是否足以回答问题仍需核对。" if excerpts else "现有资料不足以确认，不能据此补写答案。",
                "excerpts": excerpts, "library_revision": self.library["revision"],
                "expert_reviewed": False, "external_network_used": False}
