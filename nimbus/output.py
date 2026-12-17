"""Проверка ссылок на справку до выдачи очередного фрагмента SSE."""
import re

REFERENCE = re.compile(r"\[([\w.-]+)\s+v(\d+)\]", re.I)


def split_references(text, allowed, *, final=False):
    """Модель может разбить ссылку или следующий за ней URL между токенами."""
    parts = []
    while text:
        start = text.find("[")
        if start < 0:
            return "".join(parts) + text, ""
        parts.append(text[:start])
        text = text[start:]
        end = text.find("]")
        if end < 0:
            if len(text) > 160 or final:
                return "".join(parts) + text, ""
            break
        label = text[:end+1]
        match = REFERENCE.fullmatch(label)
        if not match:
            parts.append(label)
            text = text[end+1:]
            continue
        rest = text[end+1:]
        if not rest and not final:
            break
        if rest.startswith("("):
            closing = rest.find(")")
            if closing < 0 and not final:
                break
            rest = rest[closing+1:] if closing >= 0 else ""
        if (match[1], int(match[2])) in allowed:
            parts.append(label)
        text = rest
    return "".join(parts), text


def format_draft(body):
    return (
        f"Черновик обращения · {body['service_id']} · {body['priority']}\n"
        f"{body['subject']}\n{body['description']}\n"
        "Проверьте текст. Для отправки подтвердите предложение отдельной командой confirm."
    )
