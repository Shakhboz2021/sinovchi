"""Muammo aniq aytilsin: qaysi modul, qaysi fayl va qator, nega. Sabab — vosita xabarining tarjimasi; tanilmasa taxmin qilinmaydi, xabarning o'zi beriladi."""
import re

from .lang import LANGS, split_name

_Q = r"['\"‘’`«]?([^'\"‘’`»\n]+?)['\"‘’`»]?"
# naqsh → (uz, ru, en); {0}, {1} — xabardagi nomlar, tarjima qilinmaydi
CAUSES = [(re.compile(rx, re.I), t) for rx, t in (
    (r"extra arguments? '([^']+)' in call|No named parameter with the name '([^']+)'|named parameter '([^']+)' isn't defined|Cannot find a parameter with this name: (\S+)",
     ("«{0}» degan ortiqcha argument berilgan, chaqirilgan funksiyada bunday parametr yo'q", "передан лишний аргумент «{0}»: у вызываемой функции такого параметра нет",
      "an extra argument “{0}” is passed: the called function has no such parameter")),
    (r"missing arguments? for parameters? '([^']+)'|required (?:named )?parameter '([^']+)'|No value passed for parameter '([^']+)'",
     ("majburiy «{0}» argumenti berilmagan", "не передан обязательный аргумент «{0}»", "the required argument “{0}” is not passed")),
    (r"no such module '([^']+)'|Cannot find module '([^']+)'|No module named '([^']+)'|Target of URI doesn't exist: '([^']+)'",
     ("«{0}» moduli topilmadi: ulanmagan yoki o'rnatilmagan", "модуль «{0}» не найден: не подключён или не установлен", "the module “{0}” was not found: not linked or not installed")),
    (r"There's no constant named '([^']+)' in '([^']+)'|(?:type|value of type) '[^']+' has no member '([^']+)'|Property '([^']+)' does not exist on type|"
     r"The (?:getter|setter|method|named parameter) '([^']+)' isn't defined|has no attribute '([^']+)'",
     ("«{0}» degan nom u yerda yo'q: o'chirilgan yoki nomi o'zgargan bo'lishi mumkin", "имени «{0}» там нет: возможно, его удалили или переименовали",
      "there is no “{0}” there: it may have been removed or renamed")),
    (r"cannot find (?:type )?'([^']+)' in scope|Cannot find name '([^']+)'|Unresolved reference:? '?([\w.]+)|name '([^']+)' is not defined|Undefined name '([^']+)'",
     ("«{0}» nomi topilmadi: e'lon qilinmagan yoki import qilinmagan", "имя «{0}» не найдено: не объявлено или не импортировано", "the name “{0}” was not found: not declared or not imported")),
    (r"cannot convert (?:value|return expression) of type '([^']+)' to .*?type '([^']+)'|Type '([^']+)' is not assignable to type '([^']+)'|incompatible types: (\S+) cannot be converted to (\S+)|"
     r"argument type '([^']+)' can't be assigned to the parameter type '([^']+)'",
     ("turlar mos emas: «{0}» berilgan, «{1}» kerak", "типы не совпадают: передан «{0}», нужен «{1}»", "types do not match: “{0}” is given, “{1}” is needed")),
    (r"Arguments of a constant creation must be constant", ("const obyektga o'zgaruvchan qiymat berilgan", "в const-объект передано не константное значение", "a const object is given a value that is not constant")),
    (r"Failed to clone repository (\S+?):?(?:\s|$)", ("tashqi paket yuklanmadi: {0} ga ulanib bo'lmadi yoki ruxsat yo'q", "внешний пакет не загружен: нет доступа к {0}", "an outside package was not downloaded: no access to {0}")),
    (r"XCTAssertEqual failed: \(\"(.{1,80}?)\"\) is not equal to \(\"(.{1,80}?)\"\)", ("«{0}» va «{1}» teng chiqishi kerak edi", "значения «{0}» и «{1}» должны были совпасть", "“{0}” and “{1}” had to be equal")),
    (r"AssertionError: (.{1,60}?) != (.{1,60}?)(?: :|$)", ("«{0}» va «{1}» teng chiqishi kerak edi", "значения «{0}» и «{1}» должны были совпасть", "“{0}” and “{1}” had to be equal")),
    (r"expected:?\s*<?(.{1,80}?)>?\s*(?:\n\s*|,?\s+)(?:actual|but was|received|got):?\s*<?(.{1,80}?)>?\s*(?:$|\n)", ("kutilgani: {0}, chiqqani: {1}", "ожидалось: {0}, получено: {1}", "expected: {0}, got: {1}")),
    (r"Expectation failed: (.{1,110}?)\s*(?:$|\n)", ("shu shart bajarilmadi: {0}", "не выполнено условие: {0}", "this condition did not hold: {0}")),
    (r"no element found: line 1, column 0", ("fayl bo'sh", "файл пустой", "the file is empty")),
    (r"mazmuni (\.\w+) emas", ("faylning ichi {0} emas, kengaytmasi noto'g'ri", "содержимое файла не {0}, расширение неверное", "the content is not {0}: the extension is wrong")),
    (r"hisobot topilmadi.*chiqish kodi 0", ("buyruq xatosiz tugadi, lekin test natijasi fayli chiqmadi: bu modulda test yo'q bo'lishi mumkin",
                                            "команда завершилась без ошибки, но файла с результатами нет: возможно, в этом модуле нет тестов",
                                            "the command ended without an error but left no result file: this module may have no tests")),
    (r"hisobot topilmadi", ("buyruq xato bilan to'xtadi, test natijasi fayli chiqmadi", "команда остановилась с ошибкой, файла с результатами нет", "the command stopped with an error and left no result file")),
)]


def cause(message: str, lang: str) -> str:
    """Tanilgan sabab, bo'lmasa bo'sh."""
    for rx, text in CAUSES:
        m = rx.search(message or "")
        if m:
            got = [g.strip() for g in m.groups() if g is not None]
            return text[LANGS.index(lang)].format(*got)
    return ""


def place(where: str) -> tuple:
    """«a/b/C.swift:10» → ("C.swift", "10"); fayl bo'lmasa ("", "")."""
    m = re.match(r"(?:.*: )?([^\s:]+\.\w+)(?::(\d+))?(?::\d+)?$", where.strip())
    return (m[1].rsplit("/", 1)[-1], m[2] or "") if m else ("", "")


def detail(item: dict, topic: str, lang: str) -> dict:
    """{module, test, file, line, cause} — bittasi noma'lum bo'lsa bo'sh."""
    msg = item["message"] or ""
    file, line = place(item["where"])
    test = "" if item["rule"] or topic == "build" else split_name(item["name"])[1]
    if test:
        spots = re.findall(r"([\w./+-]+\.(?:swift|kt|java|dart|py|ts|tsx|js|jsx|go|rs|cs))\D{1,9}(\d+)", msg)
        file, line = (spots[-1][0].rsplit("/", 1)[-1], spots[-1][1]) if spots else ("", "")
    return {"module": "" if item["repo"] == "_all" else item["repo"], "test": test, "file": file, "line": line, "cause": cause(msg, lang)}
