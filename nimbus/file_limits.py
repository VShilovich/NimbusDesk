"""Проверка размера одного файла по лимитам из найденного документа."""
import re
from decimal import Decimal


SIZE_PATTERN = r"(\d+(?:[.,]\d+)?)\s*(МиБ|ГиБ)\b"
PLAN_LIMIT = re.compile(r"(\w+)\s*[—–-]\s*" + SIZE_PATTERN, re.I)


def mentioned_plan(question, limits):
    matches = []
    for plan in limits:
        if re.search(rf"\b{re.escape(plan)}\b", question, re.I):
            matches.append(plan)
    return matches[0] if len(matches) == 1 else None


def size_mib(number, unit):
    value = Decimal(number.replace(",", "."))
    if unit.lower() == "гиб":
        return value * 1024
    return value


def file_rule(question, documents):
    sizes = re.findall(SIZE_PATTERN, question, re.I)
    if len(sizes) != 1 or re.search(r"\d[ \u00a0]\d{3}\s*[МГ]иБ", question, re.I):
        return None
    for doc in documents:
        text = doc["text"]
        if doc["source_kind"] != "manual" or not text or "размер одного файла" not in text.lower():
            continue
        limits = {}
        for plan, number, unit in PLAN_LIMIT.findall(text):
            limits[plan] = size_mib(number, unit)
        if limits:
            return {
                "size": size_mib(*sizes[0]),
                "limits": limits,
                "mentioned_plan": mentioned_plan(question, limits),
                "source": f"[{doc['document_id']} v{doc['version']}]",
            }
    return None


def size_answer(rule, plan):
    if not plan:
        return "Уточните, для какого тарифа нужно проверить размер файла."
    limit = rule["limits"].get(plan)
    if limit is None:
        return f"В документе {rule['source']} нет лимита для тарифа {plan}."
    size = rule["size"]
    if size > limit:
        verdict = f"Файл размером {size:f} МиБ превышает лимит. Загрузить его целиком нельзя."
    else:
        verdict = f"Файл размером {size:f} МиБ укладывается в лимит одного файла."
    return f"На тарифе {plan} лимит одного файла составляет {limit:f} МиБ. {verdict} {rule['source']}"
