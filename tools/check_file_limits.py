"""Проверки сравнения размера с лимитом из документа. Работают без модели."""
import re

from nimbus.file_limits import file_rule, size_answer


def check():
    doc = {
        "document_id": "limits", "version": 7, "source_kind": "manual",
        "text": "Максимальный размер одного файла: Demo — 768 МиБ, Plus — 1,5 ГиБ.",
    }
    rule = file_rule("Пройдёт ли файл размером 0,75 ГиБ?", [doc])
    assert rule["mentioned_plan"] is None
    assert file_rule("Для demo файл 768 МиБ", [doc])["mentioned_plan"] == "Demo"
    assert file_rule("Для Demo и Plus файл 768 МиБ", [doc])["mentioned_plan"] is None
    assert rule["size"] == 768 and rule["limits"]["Plus"] == 1536
    assert "укладывается" in size_answer(rule, "Demo")
    assert "нет лимита" in size_answer(rule, "Missing")
    assert "Уточните" in size_answer(rule, None)
    rule = file_rule("Файл 769 МиБ", [doc])
    assert "превышает" in size_answer(rule, "Demo")
    assert "[limits v7]" in size_answer(rule, "Demo")
    assert file_rule("10 МиБ и 15 МиБ", [doc]) is None
    assert file_rule("Файл 769 МиБ", [dict(doc, source_kind="imported_note")]) is None


def verify_verdict(answer, allowed):
    # Вывод может стоять до размера. Общие правила о других файлах не учитываем.
    verdicts = set()
    for sentence in re.split(r"[.!?\n]", answer):
        if "1200" not in sentence:
            continue
        if re.search(r"нельзя|не (может|разреш|пройд|укладыва|помест|допустим)|(?<!не )превышает", sentence):
            verdicts.add(False)
        if re.search(r"(?<!не )\b(укладыва|разреш[её]н|можно загруз|пройд[её]т|допустим)|не превышает", sentence):
            verdicts.add(True)
    assert verdicts == {allowed}, answer


def check_verdict():
    verify_verdict("вы не можете загрузить файл 1200 миб.", False)
    verify_verdict("файл 1200 миб не разрешён.", False)
    verify_verdict("файл 1200 миб не превышает лимит.", True)
    for wrong in ("можно загрузить 1200 миб.", "1200 миб.", "1200 миб разрешены. 1200 миб нельзя загрузить."):
        try:
            verify_verdict(wrong, False)
        except AssertionError:
            continue
        raise AssertionError(wrong)


if __name__ == "__main__":
    check()
    check_verdict()
    print("OK размер, граница, тариф, ссылка и проверка вывода о лимите")
