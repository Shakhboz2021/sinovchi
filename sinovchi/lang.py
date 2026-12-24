"""Uch tildagi matnlar (uz, ru, en) va topilmalarni odam tushunadigan toifalarga ajratish.

Ruschada son bilan kelishik o'zgaradi, shuning uchun jumlalar «Проверок: 5» ko'rinishida.
"""
import re

from .kinds import base, title

LANGS = ("uz", "ru", "en")
NAMES = {"uz": "O'zbekcha", "ru": "Русский", "en": "English"}

KINDS = {   # tur → (ru, en)
    "be.unit": ("Тесты бэкенда", "Backend tests"), "be.integration": ("Интеграционные тесты", "Integration tests"),
    "be.api": ("Контракт API", "API contract"), "be.security": ("Безопасность API", "API security"), "be.load": ("Нагрузка", "Load"),
    "be.static": ("Анализ кода бэкенда", "Backend code analysis"), "mob.unit": ("Мобильные тесты", "Mobile tests"),
    "mob.widget": ("Тесты виджетов", "Widget tests"), "mob.contract": ("Мобильный контракт", "Mobile contract"),
    "mob.golden": ("Снимки экранов", "Golden tests"), "mob.e2e": ("Мобильные сценарии", "Mobile end-to-end"),
    "mob.i18n": ("Переводы приложения", "App translations"), "mob.static": ("Анализ мобильного кода", "Mobile code analysis"),
    "app.audit": ("Аудит приложения", "App audit"), "bin.audit": ("Аудит программы", "Binary audit"),
    "image.audit": ("Аудит образа Docker", "Docker image audit"), "web.unit": ("Тесты сайта", "Web tests"),
    "web.static": ("Анализ кода сайта", "Web code analysis"), "web.e2e": ("Сценарии в браузере", "Browser scenarios"),
    "web.smoke": ("Страница в браузере", "Page in a browser"), "src.inventory": ("Состав файлов", "File inventory"),
    "src.secrets": ("Секреты и личные данные", "Secrets and personal data"), "src.formats": ("Форматы и синтаксис", "Formats and syntax"),
    "sec.sast": ("Безопасность кода", "Code security"), "sec.deps": ("Сторонние пакеты", "Third-party packages"), "sec.dast": ("Безопасность стенда", "Live site security"),
    "sec.infra": ("Настройки сервера", "Server settings"), "src.license": ("Лицензии и состав пакетов", "Licences and package list"),
    "web.perf": ("Скорость страницы", "Page speed"), "db.migration": ("Миграции базы", "Database migrations"),
    "test.mutation": ("Качество тестов: мутации", "Test quality: mutations"), "test.coverage": ("Качество тестов: покрытие", "Test quality: coverage"),
    "test.flaky": ("Качество тестов: нестабильные", "Test quality: flaky tests"),
    "acceptance": ("Приёмочные сценарии", "Acceptance scenarios"), "regression": ("Регрессия", "Regression"), "manual": ("Ручная проверка", "Manual QA"),
}

VERDICT = {
    "yes": ("Chiqarish mumkin", "Можно выпускать", "Ready to release"),
    "conditional": ("Shartli: qamrov to'liq emas", "Условно: проверено не всё", "Conditional: not everything was checked"),
    "no": ("Hozircha chiqarmang: avval tuzatish kerak", "Пока не выпускать: сначала исправить", "Do not release yet: fixes needed first"),
}

T = {   # kalit → (uz, ru, en)
    "checked": ("{name} loyihasi tekshirildi.", "Проект {name} проверен.", "The project {name} has been checked."),
    "head.yes": ("Hammasi joyida, tekshiruvlar to'liq o'tdi.", "Всё в порядке, проверки пройдены.", "All good, every check passed."),
    "head.warn": ("Yiqilgan tekshiruv yo'q, {n} ta ogohlantirish bor.", "Ошибок нет, предупреждений: {n}.", "Nothing failed. Warnings: {n}."),
    "head.conditional": ("Yiqilgan tekshiruv yo'q, lekin e'tibor beradigan joylari bor.", "Ошибок нет, но есть на что обратить внимание.",
                         "Nothing failed, but some things need attention."),
    "head.no": ("Tuzatish kerak bo'lgan joylar topildi.", "Найдено то, что нужно исправить.", "Some things need to be fixed."),
    # raqamlar: testlar darajasi bo'yicha, qoida tekshiruvlari alohida (levels.py)
    "lv.unit": ("Unit testlar", "Модульные тесты (unit)", "Unit tests"), "lv.joint": ("Integratsion va API testlar", "Интеграционные и API-тесты", "Integration and API tests"),
    "lv.ui": ("UI testlar", "Тесты интерфейса (UI)", "UI tests"), "lv.e2e": ("E2E testlar", "Сквозные тесты (E2E)", "End-to-end tests"),
    "lw.unit": ("kodning alohida bo'laklari to'g'ri ishlashi", "отдельные части кода работают верно", "single parts of the code work correctly"),
    "lw.joint": ("qismlar va API birga ishlashi", "части системы и API работают вместе", "parts and the API work together"),
    "lw.ui": ("ekran, tugma va ko'rinish", "экраны, кнопки и внешний вид", "screens, buttons and appearance"),
    "lw.e2e": ("foydalanuvchi yo'li boshidan oxirigacha", "путь пользователя от начала до конца", "the whole path of a user"),
    "lv.off": ("run bo'lmadi", "не запускались", "did not run"), "lv.ok": ("{ok} / {all} o'tdi", "{ok} из {all} пройдено", "{ok} of {all} passed"),
    "lv.bad": ("{n} yiqildi", "с ошибкой: {n}", "{n} failed"), "lv.skip": ("{n} o'tkazib yuborildi", "пропущено: {n}", "{n} skipped"),
    "lv.broken": ("run bo'lmadi: {list}", "не запустились: {list}", "did not run: {list}"),
    "l.tests": ("Loyihaning o'z testlari", "Собственные тесты проекта", "The project's own tests"),
    "l.tests.by": ("Mezon: testda yozilgan kutilgan natija. Bu tashqi standart emas.", "Критерий: ожидаемый результат, записанный в тесте. Это не внешний стандарт.",
                   "Measured against the result each test expects, not against an outside standard."),
    "say.tests": ("Avval loyihaning o'z testlari.", "Сначала собственные тесты проекта.", "First, the project's own tests."),
    "say.level": ("{name}, ya'ni {what}: {all} tadan {ok} tasi o'tdi", "{name}, то есть {what}: пройдено {ok} из {all}", "{name}, meaning {what}: {ok} of {all} passed"),
    "say.level.no": ("{name} run bo'lmadi", "{name}: не запустились", "{name} did not start"),
    "say.bad": (", {n} tasi yiqildi", ", с ошибкой: {n}", ", {n} failed"),
    "say.broken": (", lekin {list} testlari run bo'lmadi", ", но тесты {list} не запустились", ", but the tests of {list} did not run"),
    "say.off": ("Bu safar run bo'lmagani: {list}.", "В этот раз не запускались: {list}.", "Not run this time: {list}."),
    "say.skip": (", {n} tasi o'tkazib yuborildi", ", пропущено: {n}", ", {n} skipped"),
    "l.off": ("Bu safar run bo'lmagan testlar", "Какие тесты не запускались", "Tests that did not run"),
    "off.unit": ("mayda hisob yoki mantiq xatosi", "мелкая ошибка в расчётах или логике", "a small error in calculation or logic"),
    "off.joint": ("qismlar yoki server bilan aloqadagi uzilish", "сбой между частями системы или с сервером", "a break between parts or with the server"),
    "off.ui": ("buzuq ekran yoki ishlamaydigan tugma", "сломанный экран или нерабочая кнопка", "a broken screen or a dead button"),
    "off.e2e": ("foydalanuvchining yarim yo'lda to'xtab qolishi", "действие, которое не доходит до конца", "a user getting stuck halfway"),
    "l.off.risk": ("Bilinmay qolishi mumkin: {what}", "Можно не заметить: {what}", "Could go unnoticed: {what}"),
    "say.off.risk": ("Shuning uchun bular bilinmay qolishi mumkin: {list}.", "Поэтому можно не заметить: {list}.", "So these could go unnoticed: {list}."),
    "l.checks": ("Qoida bo'yicha tekshiruvlar", "Проверки по правилам", "Rule checks"),
    "l.found": ("topilma: {n}", "замечаний: {n}", "findings: {n}"), "l.clean": ("topilma yo'q", "замечаний нет", "nothing found"),
    "l.by": ("asosi: {list}", "по: {list}", "by: {list}"),
    "say.checks": ("Endi qoida bo'yicha tekshiruvlar, bular test emas. {n} xil tekshiruv run bo'ldi", "Теперь проверки по правилам, это не тесты. Видов проверок: {n}",
                   "Next, rule checks. These are not tests. Kinds of checks: {n}"),
    "say.checks.bad": (", topilma chiqqani: {list}.", ", замечания есть здесь: {list}.", ", findings in: {list}."), "say.checks.ok": (", topilma yo'q.", ", замечаний нет.", ", nothing found."),
    "l.std": ("{seen} / {all} band qisman ko'rildi", "частично проверено пунктов: {seen} из {all}", "{seen} of {all} items partly checked"),
    "l.std.bad": ("topilma bor bandlar: {n}", "пунктов с замечаниями: {n}", "items with findings: {n}"),
    "say.std": ("Bu tekshiruvlar shu standartlarga tayanadi: {list}. Bu sertifikat emas: har bandning bir qismi avtomatik ko'riladi.",
                "Эти проверки опираются на стандарты: {list}. Это не сертификат: автоматически проверяется часть каждого пункта.",
                "These checks follow the standards: {list}. This is not a certificate: only a part of each item is checked automatically."),
    "say.std.none": ("Bu natijada standart bandlari ko'rsatilmagan, qayta tekshirish kerak.", "В этом результате нет привязки к стандартам, нужна повторная проверка.",
                     "This result is not linked to any standard. Run the check again."),
    "broken": ("{title}: {module}, {kind}.", "{title}: {module}, {kind}.", "{title}: {module}, {kind}."),
    "problem": ("{i}-muammo: {title}.", "Проблема {i}: {title}.", "Problem {i}: {title}."),
    "problem.todo": ("Nima qilish kerak: {todo}", "Что сделать: {todo}", "What to do: {todo}"),
    "d.module": ("Modul: {x}.", "Модуль: {x}.", "Module: {x}."), "d.test": ("Test: {x}.", "Тест: {x}.", "Test: {x}."),
    "d.place": ("Joyi: {file}, {line}-qator.", "Место: {file}, строка {line}.", "Place: {file}, line {line}."), "d.file": ("Fayl: {file}.", "Файл: {file}.", "File: {file}."),
    "d.cause": ("Sababi: {x}.", "Причина: {x}.", "Reason: {x}."), "d.raw": ("Aniq xabari ekranda.", "Точное сообщение на экране.", "The exact message is on screen."),
    "d.more": ("Shunga o'xshagan yana {n} ta joy bor.", "Похожих мест ещё: {n}.", "Similar places: {n} more."),
    "l.module": ("Modul", "Модуль", "Module"), "l.test": ("Test", "Тест", "Test"), "l.place": ("Joyi", "Место", "Place"), "l.cause": ("Sababi", "Причина", "Reason"),
    "l.raw": ("Xabar", "Сообщение", "Message"), "l.eg": ("masalan: {x}", "например: {x}", "for example: {x}"),
    "risk": ("Nima bo'lishi mumkin", "Чем это грозит", "What could happen"),
    "more": ("Yana {n} xil muammo hisobotda.", "Остальное в отчёте, ещё видов проблем: {n}.", "The report lists more kinds of problems: {n}."),
    "warn": ("Bundan tashqari {n} ta ogohlantirish bor. Ular chiqarishni to'smaydi, lekin ko'rib chiqing.",
             "Кроме того, предупреждений: {n}. Выпуску они не мешают, но посмотрите их.",
             "There are also warnings: {n}. They do not block the release, but please review them."),
    "warn.top": ("Eng ko'pi: {x}, {n} ta, masalan {file} faylida.", "Больше всего: {x}, {n}, например в файле {file}.", "Most of them: {x}, {n}, for example in {file}."),
    "shots": ("Tekshiruv paytida olingan ekran ko'rinishlari.", "Снимки экрана, сделанные во время проверки.", "Screenshots taken during the check."),
    "reg.new": ("Oldingi run'ga nisbatan yangi xatolar: {n}", "По сравнению с прошлым запуском новых ошибок: {n}", "New failures since the previous run: {n}"),
    "reg.none": ("Oldingi run'ga nisbatan yangi xato yo'q", "По сравнению с прошлым запуском новых ошибок нет", "No new failures since the previous run"),
    "reg.fixed": (", tuzalgani: {n}", ", исправлено: {n}", ", fixed: {n}"), "reg.tests": (", yangi testlar: {n}", ", новых тестов: {n}", ", new tests: {n}"),
    "end.yes": ("Xulosa: chiqarish mumkin. Yakuniy qaror sizniki.", "Итог: можно выпускать. Окончательное решение за вами.",
                "Conclusion: ready to release. The final decision is yours."),
    "end.warn": ("Xulosa: chiqarish mumkin, lekin avval ogohlantirishlarni ko'rib chiqing. Yakuniy qaror sizniki.",
                 "Итог: можно выпускать, но сначала посмотрите предупреждения. Окончательное решение за вами.",
                 "Conclusion: ready to release, but review the warnings first. The final decision is yours."),
    "end.conditional": ("Xulosa: shartli ravishda chiqarish mumkin. Avval ogohlantirishlar va qamrovni ko'rib chiqing.",
                        "Итог: выпускать можно условно. Сначала посмотрите предупреждения и что осталось непроверенным.",
                        "Conclusion: a conditional yes. First review the warnings and what was not checked."),
    "end.no": ("Xulosa: hozircha chiqarmang. Avval yiqilganlarni tuzating, keyin qayta tekshiring.",
               "Итог: пока не выпускайте. Исправьте ошибки и проверьте ещё раз.", "Conclusion: do not release yet. Fix the failures, then check again."),
    # yozuvlar
    "l.kinds": ("Nimalar tekshirildi", "Что проверено", "What was checked"), "l.warn": ("Ogohlantirishlar", "Предупреждения", "Warnings"),
    "l.more": ("yana {n} ta, hisobotda", "ещё {n}, в отчёте", "{n} more in the report"),
    "l.prev": ("Oldingi run bilan", "По сравнению с прошлым запуском", "Compared with the previous run"),
    "l.newbad": ("Yangi xato", "Новые ошибки", "New failures"), "l.fixed": ("Tuzaldi", "Исправлено", "Fixed"), "l.newtests": ("Yangi test", "Новые тесты", "New tests"),
    "l.base": ("baza: {x}", "база: {x}", "baseline: {x}"), "l.full": ("To'liq hisobot: report.html", "Полный отчёт: report.html", "Full report: report.html"),
    # odam uchun sahifa
    "p.title": ("Tekshiruv natijasi", "Результат проверки", "Check result"), "p.fix": ("Tuzatish kerak", "Нужно исправить", "Needs fixing"),
    "p.none": ("Tuzatish kerak bo'lgan narsa topilmadi.", "Исправлять ничего не нужно.", "Nothing needs fixing."),
    "p.look": ("Ko'rib chiqing", "Посмотрите", "Please review"), "p.todo": ("Nima qilish kerak", "Что сделать", "What to do"),
    "p.where": ("Qayerda", "Где", "Where"), "p.moreplaces": ("yana {n} ta joyda", "и ещё мест: {n}", "and more places: {n}"),
    "p.prev": ("Oldingi tekshiruvga nisbatan", "По сравнению с прошлой проверкой", "Compared with the previous check"),
    "p.prev.n": ("Tuzaldi: {fixed}, yangi muammo: {new}, hali turibdi: {still}.", "Исправлено: {fixed}, новых проблем: {new}, осталось: {still}.",
                 "Fixed: {fixed}, new problems: {new}, still there: {still}."),
    "p.prev.stop": ("Oldin run bo'lgan, bu safar run bo'lmagan testlar", "Раньше выполнялись, в этот раз нет", "Ran before, did not run this time"),
    "p.prev.new": ("Yangi muammolar", "Новые проблемы", "New problems"),
    "p.off": ("Xato emas deb belgilangan", "Отмечено как не ошибка", "Marked as not a problem"), "p.off.why": ("Sababi", "Причина", "Reason"),
    "p.ref": ("Standart", "Стандарт", "Standard"), "p.std": ("Standartlar bo'yicha", "По стандартам", "Against the standards"),
    "p.std.n": ("{name}: {all} banddan {seen} tasi qisman tekshirildi, muammo chiqqani {bad} ta",
                "{name}: пунктов {all}, частично проверено {seen}, с замечаниями {bad}", "{name}: {seen} of {all} items partly checked, {bad} with findings"),
    "p.std.note": ("Bu muvofiqlik sertifikati emas: avtomatik tekshiruv har bandning bir qismini ko'radi, qolganini odam tekshiradi.",
                   "Это не сертификат соответствия: автоматическая проверка видит только часть каждого пункта, остальное проверяет человек.",
                   "This is not a certificate of compliance: automatic checks see only a part of each item, a person has to check the rest."),
    "s.found": ("Muammo topildi", "Есть замечания", "Findings"), "s.clean": ("Qisman tekshirildi, muammo topilmadi", "Частично проверено, замечаний нет", "Partly checked, nothing found"),
    "s.off": ("Bu safar tekshirilmadi", "В этот раз не проверялось", "Not checked this time"),
    "s.manual": ("Avtomatik tekshiruvimiz yo'q, odam ko'radi", "Автоматической проверки нет, смотрит человек", "No automatic check here, a person has to look"),
    "s.req": ("Talab: ", "Требование: ", "Requirement: "),
    "s.by": ("Tekshirgan", "Чем проверено", "Checked by"), "s.can": ("Tekshira oladi", "Чем можно проверить", "Can be checked by"),
    "s.n": ("xato {bad}, ogohlantirish {warn}", "ошибок {bad}, предупреждений {warn}", "errors {bad}, warnings {warn}"),
    "s.none": ("Bu loyihaga aloqasi topilmadi", "К этому проекту не относится", "Does not seem to apply to this project"),
    "p.next": ("Keyingi qadam", "Следующий шаг", "Next step"),
    "p.next.bad": ("Shu natija bilan birga berilgan fix.md faylini kod yordamchingizga bering: unda aniq joylar, buyruqlar va qoidalar bor. Tuzatgach, qayta tekshirtiring.",
                   "Передайте файл fix.md из этого результата своему помощнику по коду: в нём точные места, команды и правила. После исправления проверьте ещё раз.",
                   "Give the fix.md file from this result to your coding assistant: it has exact places, commands and rules. Then run the check again."),
    "p.next.ok": ("Yakuniy qarorni odam qabul qiladi.", "Окончательное решение принимает человек.", "A person makes the final decision."),
    "p.notrun": ("Bu tekshiruv bajarilmadi", "Эта проверка не выполнена", "This check did not run"),
    "p.notrun.todo": ("Loyihada xato bor degani emas: tekshiruvning o'zi ishga tushmadi. Sababini ko'ring va qayta yuriting.",
                      "Это не значит, что в проекте ошибка: не запустилась сама проверка. Посмотрите причину и повторите.",
                      "This does not mean the project is broken: the check itself did not start. See the reason and run it again."),
    "dirty": ("Test loyihada ortiqcha fayl qoldirdi", "Тест оставил лишние файлы в проекте", "The test left extra files in the project"),
    "dirty.todo": ("Testlar o'tgan, lekin o'zidan keyin tozalamadi. Faylni e'tiborsizlar ro'yxatiga qo'shing yoki testni tuzating.",
                   "Сами тесты прошли, но не убрали за собой. Добавьте файл в список игнорируемых или исправьте тест.",
                   "The tests passed but did not clean up. Add the file to the ignore list or fix the test."),
    "why.report": ("Test tugadi, lekin natija fayli topilmadi.", "Тест завершился, но файл результата не найден.", "The tests finished, but no result file was found."),
    "why.time": ("Ajratilgan vaqt tugadi.", "Закончилось отведённое время.", "It ran out of time."),
    "why.tool": ("Kerakli dastur topilmadi.", "Не найдена нужная программа.", "A required program was not found."),
    "why.other": ("Sababi natija papkasidagi logda.", "Причина в журнале, в папке результата.", "The reason is in the log, in the result folder."),
    "p.gaps": ("Tekshirilmagan yo'nalishlar", "Что не проверялось", "What was not checked"),
}

# toifa → ((uz sarlavha, nima qilish), (ru …), (en …))
TOPICS = {
    "secret": (("Kodda maxfiy kalit yoki parol bor", "Kalitni almashtiring va koddan olib tashlang, sir omborida saqlang."),
               ("В коде есть секретный ключ или пароль", "Замените ключ, уберите его из кода и храните в хранилище секретов."),
               ("A secret key or password is in the code", "Replace the key, remove it from the code and keep it in a secret store.")),
    "pii": (("Shaxsiy ma'lumotga o'xshash qiymat bor", "Haqiqiy odamniki bo'lsa, o'ylab topilgan qiymatga almashtiring."),
            ("Есть значение, похожее на личные данные", "Если это данные реального человека, замените их на вымышленные."),
            ("A value looks like personal data", "If it belongs to a real person, replace it with a made-up value.")),
    "format": (("Buzuq fayl yoki sintaksis xatosi", "Faylni tuzating, keraksiz bo'lsa o'chiring."),
               ("Повреждённый файл или ошибка синтаксиса", "Исправьте файл или удалите, если он не нужен."),
               ("A broken file or a syntax error", "Fix the file, or delete it if it is not needed.")),
    "conflict": (("Git birlashtirish belgilari qolib ketgan", "Kerakli variantni qoldirib, belgilarni o'chiring."),
                 ("Остались метки конфликта git", "Оставьте нужный вариант и удалите метки."),
                 ("Git conflict markers were left in", "Keep the right version and delete the markers.")),
    "tls": (("Xavfsiz ulanish tekshiruvi o'chirilgan", "Sertifikat tekshiruvini yoqing, aks holda trafikni birov o'qiy oladi."),
            ("Отключена проверка защищённого соединения", "Включите проверку сертификата, иначе трафик можно перехватить."),
            ("Secure connection checks are turned off", "Turn certificate checks on, otherwise traffic can be intercepted.")),
    "inject": (("Kiritilgan matn buyruq yoki so'rov bo'lib bajarilishi mumkin", "Matnni qo'shib yig'ish o'rniga parametrlardan foydalaning."),
               ("Введённый текст может выполниться как команда или запрос", "Используйте параметры вместо склейки строк."),
               ("Input text could run as a command or a query", "Use parameters instead of joining strings.")),
    "xss": (("Sahifaga tozalanmagan matn qo'yiladi", "Matnni oddiy matn sifatida qo'ying yoki tozalang."),
            ("На страницу выводится неочищенный текст", "Выводите его как обычный текст или очищайте."),
            ("Unsafe text is placed on the page", "Insert it as plain text or sanitise it.")),
    "crypto": (("Zaif shifrlash yoki tasodifiy son", "Parol, imzo yoki token uchun ishlatilsa, zamonaviy algoritmga o'ting."),
               ("Слабое шифрование или случайные числа", "Если это для паролей, подписи или токенов, возьмите современный алгоритм."),
               ("Weak encryption or random numbers", "If used for passwords, signatures or tokens, switch to a modern algorithm.")),
    "webconf": (("Himoya sozlamasi bo'sh qoldirilgan", "Sozlamani yoping yoki nega ochiqligini tasdiqlang."),
                ("Ослаблена настройка защиты", "Закройте настройку или подтвердите, что так нужно."),
                ("A protection setting is too open", "Tighten the setting or confirm it is intended.")),
    "binary": (("Dastur himoya bayroqlarisiz yig'ilgan", "Yig'ish sozlamalarida himoya bayroqlarini yoqing."),
               ("Программа собрана без защитных флагов", "Включите защитные флаги в настройках сборки."),
               ("The program was built without protection flags", "Turn on the protection flags in the build settings.")),
    "sign": (("Dastur imzosi yo'q yoki yaroqsiz", "Tarqatishdan oldin haqiqiy sertifikat bilan imzolang."),
             ("Нет действительной подписи программы", "Перед распространением подпишите настоящим сертификатом."),
             ("The program has no valid signature", "Sign it with a real certificate before you distribute it.")),
    "image": (("Konteyner sozlamasida kamchilik bor", "Dockerfile'ni tuzating va obrazni qayta yig'ing."),
              ("Недочёт в настройке контейнера", "Исправьте Dockerfile и соберите образ заново."),
              ("The container setup needs work", "Fix the Dockerfile and rebuild the image.")),
    "files": (("Fayllar tartibida kamchilik bor", "Keraksiz, bo'sh yoki juda katta fayllarni olib tashlang."),
              ("Непорядок в файлах", "Уберите лишние, пустые или слишком большие файлы."),
              ("Some files need tidying", "Remove files that are unneeded, empty or too large.")),
    "page": (("Sahifa brauzerda to'g'ri ishlamayapti", "Sahifani shu o'lchamda ochib, xatoni takrorlang va tuzating."),
             ("Страница в браузере работает неправильно", "Откройте её в этом размере, повторите ошибку и исправьте."),
             ("The page does not work correctly in a browser", "Open it at this size, reproduce the error and fix it.")),
    "rfc": (("Internet standarti (RFC) talabi bajarilmagan", "Xabardagi talabni server sozlamasida yoki kodda bajaring."),
            ("Не выполнено требование интернет-стандарта (RFC)", "Выполните требование из сообщения в настройках сервера или в коде."),
            ("An internet standard (RFC) requirement is not met", "Meet the requirement in the message in the server settings or in the code.")),
    "deps": (("Tashqi paketda ma'lum zaiflik bor", "Paketni tuzatilgan versiyaga yangilang va testlarni qayta yuriting."),
             ("В стороннем пакете есть известная уязвимость", "Обновите пакет до исправленной версии и снова запустите тесты."),
             ("A third-party package has a known vulnerability", "Update the package to the fixed version and run the tests again.")),
    "a11y": (("Sahifadan hamma ham foydalana olmaydi (WCAG)", "Ko'rsatilgan elementni WCAG mezoniga moslang: nom, tavsif, kontrast yoki tuzilma."),
             ("Страницей могут пользоваться не все (WCAG)", "Приведите указанный элемент к критерию WCAG: имя, описание, контраст или структура."),
             ("Not everyone can use the page (WCAG)", "Bring the element shown in line with the WCAG criterion: name, description, contrast or structure.")),
    "static": (("Kod tahlili xato topdi", "Ko'rsatilgan qatorni tuzating."), ("Анализ кода нашёл ошибку", "Исправьте указанную строку."),
               ("Code analysis found an error", "Fix the line shown.")),
    "app": (("Ilova faylida kamchilik bor", "Ilova sozlamasini tuzating va qayta yig'ing."),
            ("Недочёт в файле приложения", "Исправьте настройки приложения и соберите его заново."),
            ("The app file has an issue", "Fix the app settings and rebuild it.")),
    "api": (("API javobi kelishilganidan farq qiladi", "Servisni yoki sxemani bir-biriga moslang."),
            ("Ответ API отличается от описания", "Приведите сервис и схему в соответствие."),
            ("The API answer differs from its description", "Bring the service and the schema in line.")),
    "authz": (("Kirish huquqi noto'g'ri tekshiriladi", "Serverda huquq tekshiruvini qo'shing: begona foydalanuvchi ma'lumotni ko'rmasin."),
              ("Права доступа проверяются неправильно", "Добавьте проверку прав на сервере: чужие данные не должны быть видны."),
              ("Access rights are checked incorrectly", "Add the check on the server so that nobody sees other people's data.")),
    "infra": (("Server sozlamasi xavfli", "Ko'rsatilgan qatorni xabardagidek yoping, keyin xizmatni qayta ko'taring."),
              ("Опасная настройка сервера", "Исправьте указанную строку, как сказано в сообщении, и перезапустите сервис."),
              ("A server setting is unsafe", "Fix the line shown as the message says, then restart the service.")),
    "license": (("Paket litsenziyasi loyihaga to'g'ri kelmasligi mumkin", "Paketni almashtiring yoki shartini yurist bilan kelishing."),
                ("Лицензия пакета может не подойти проекту", "Замените пакет или согласуйте условия с юристом."),
                ("A package licence may not suit the project", "Replace the package, or agree the terms with a lawyer.")),
    "speed": (("Sahifa telefonda sekin ochiladi", "Katta rasm va skriptlarni kamaytiring, server javobini tezlashtiring."),
              ("Страница медленно открывается на телефоне", "Уменьшите крупные картинки и скрипты, ускорьте ответ сервера."),
              ("The page opens slowly on a phone", "Cut down large images and scripts, and speed up the server response.")),
    "migration": (("Baza migratsiyasi xavfli", "Zaxira nusxa oling va amalni bosqichlarga bo'ling."),
                  ("Опасная миграция базы", "Сделайте резервную копию и разбейте изменение на шаги."),
                  ("A database migration is risky", "Take a backup and split the change into steps.")),
    "weaktest": (("Testlar kamchilikni sezmaydi", "Shu joyni haqiqatan tekshiradigan test yozing."),
                 ("Тесты не замечают поломку", "Напишите тест, который действительно проверяет это место."),
                 ("The tests miss a defect", "Write a test that really checks this place.")),
    "flaky": (("Test goh o'tadi, goh yiqiladi", "Vaqt, tartib yoki tarmoqqa bog'liqligini toping va olib tashlang."),
              ("Тест то проходит, то падает", "Найдите зависимость от времени, порядка или сети и уберите её."),
              ("A test passes sometimes and fails sometimes", "Find what depends on time, order or the network, and remove it.")),
    "build": (("Build bo'lmadi, shu modulning testlari run bo'lmadi", "Ko'rsatilgan qatorni tuzating va qayta tekshiring: ortida yiqilgan testlar yashiringan bo'lishi mumkin."),
              ("Код не собрался, тесты этого набора не запускались", "Исправьте указанную строку и проверьте снова: за ней могут скрываться упавшие тесты."),
              ("The code did not build, so this test set did not run", "Fix the line shown and check again: failing tests may be hidden behind it.")),
    "test": (("Test yiqildi", "Testni alohida yuriting va kodda sababini toping, testni o'chirmang."),
             ("Тест не прошёл", "Запустите тест отдельно и найдите причину в коде, не удаляйте тест."),
             ("A test failed", "Run the test on its own and find the cause in the code. Do not delete the test.")),
}
_RULES = {
    "pii": ("pasport", "telefon", "pinfl", "karta"), "format": ("format-xato",), "conflict": ("merge-konflikt",), "tls": ("tls-tekshiruvsiz",),
    "inject": ("kod-bajarish", "buyruq-inyeksiya", "sql-birlashtirish", "xavfli-deserializatsiya"), "xss": ("xss",),
    "crypto": ("zaif-kripto", "zaif-tasodif"), "webconf": ("cors-ochiq", "csrf-o'chirilgan", "debug-rejim", "webview", "ochiq-http"),
    "rfc": ("jwt-tekshiruvsiz", "eski-tls", "oauth-eski-oqim", "json-takror-kalit"),
    "sign": ("imzosiz", "imzo-buzuq", "adhoc-imzo", "hardened-runtime"),
}
RULE_TOPIC = {r: t for t, rs in _RULES.items() for r in rs}
KIND_TOPIC = {"sec.infra": "infra", "src.license": "license", "web.perf": "speed", "db.migration": "migration", "test.mutation": "weaktest",
              "test.coverage": "weaktest", "test.flaky": "flaky",
              "src.secrets": "secret", "src.formats": "format", "src.inventory": "files", "sec.sast": "webconf", "sec.deps": "deps", "sec.dast": "webconf",
              "bin.audit": "binary", "image.audit": "image", "app.audit": "app", "web.smoke": "page", "be.api": "api", "be.security": "authz"}
# xabari vositadan keladigan toifalar: matn asl holida ko'rsatiladi
RAW = {"infra", "license", "speed", "migration", "weaktest", "flaky", "static", "build", "test", "api", "authz", "a11y", "deps", "rfc"}


def tr(key: str, lang: str, **kw) -> str:
    return T[key][LANGS.index(lang)].format(**kw)


def verdict(level: str, lang: str) -> str:
    return VERDICT[level][LANGS.index(lang)]


def kind_title(kind: str, lang: str) -> str:
    k = KINDS.get(base(kind))
    return title(kind) if lang == "uz" or not k else k[LANGS.index(lang) - 1]


def reason(message: str, lang: str) -> str:
    """Tekshiruv nega bajarilmadi: o'zbekchada asl xabar, boshqa tilda — tanish sabablarning tarjimasi."""
    if lang == "uz" and message:
        return message
    m = message or ""
    key = ("report" if "hisobot topilmadi" in m else "time" if re.search(r"vaqt|timeout", m) else
           "tool" if re.search(r"topilmadi|not found|kerak", m) else "other")
    return tr(f"why.{key}", lang)


def join(items: list, lang: str) -> str:
    if lang != "uz":                                     # nomlarning o'zida «и» / «and» bor
        return ", ".join(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " va " + items[-1]


def split_name(name: str) -> tuple:
    """«qoida @ joy» → (qoida, joy); boshqa nomlar — ("", nom)."""
    rule, sep, where = name.partition(" @ ")
    return (rule, where) if sep else ("", name)


def topic(kind: str, name: str) -> str:
    kb = base(kind)
    rule, _ = split_name(name)
    if name.startswith("RFC "):
        return "rfc"
    if name.startswith("yig'ilmadi: "):
        return "build"
    if kb == "web.smoke" and name.startswith("WCAG"):
        return "a11y"
    if rule in RULE_TOPIC:
        return RULE_TOPIC[rule]
    if re.match(r"env-sir|tarixda-sir|ichida-", rule):
        return "secret"
    return KIND_TOPIC.get(kb) or ("static" if kb.endswith(".static") else "test")


def explain(t: str, lang: str) -> tuple:
    """(sarlavha, nima qilish kerak)."""
    return TOPICS[t][LANGS.index(lang)]


# toifa → tuzatilmasa nima bo'lishi mumkin (uz, ru, en). Bo'lishi aniq emas — ehtimol.
RISK = {
    "secret": ("Kodni ko'rgan har kim shu kalit bilan tizimga kirishi mumkin.", "Любой, кто видит код, может войти в систему с этим ключом.", "Anyone who sees the code could enter the system with this key."),
    "pii": ("Haqiqiy odamniki bo'lsa, uning ma'lumoti begonalarga tarqalishi mumkin.", "Если это реальный человек, его данные могут попасть к посторонним.",
            "If it is a real person, their data could reach strangers."),
    "format": ("Shu faylga tayangan qism ishga tushmasligi mumkin.", "Часть, которая использует этот файл, может не запуститься.", "The part that uses this file may not start."),
    "conflict": ("Kod build bo'lmasligi yoki ikki variantdan noto'g'risi ishlab ketishi mumkin.", "Код может не собраться, или сработает не тот вариант.", "The code may not build, or the wrong version may run."),
    "tls": ("Begona odam aloqa o'rtasiga kirib, parol va ma'lumotlarni o'qishi mumkin.", "Посторонний может вклиниться в соединение и прочитать пароли и данные.",
            "A stranger could get into the connection and read passwords and data."),
    "inject": ("Hujumchi bazani o'qishi, o'zgartirishi yoki serverda o'z buyrug'ini bajarishi mumkin.", "Злоумышленник может прочитать или изменить базу либо выполнить свою команду на сервере.",
               "An attacker could read or change the database, or run commands on the server."),
    "xss": ("Hujumchi foydalanuvchi nomidan ish qilishi yoki uning sessiyasini o'g'irlashi mumkin.", "Злоумышленник может действовать от имени пользователя или украсть его сессию.",
            "An attacker could act as the user or steal their session."),
    "crypto": ("Parol yoki token topib olinishi, imzo soxtalashtirilishi mumkin.", "Пароль или токен могут подобрать, а подпись подделать.", "A password or token could be guessed, or a signature forged."),
    "webconf": ("Begona sayt yoki odam yopiq bo'lishi kerak joyga yetib borishi mumkin.", "Чужой сайт или человек может добраться до того, что должно быть закрыто.",
                "Another site or person could reach what should be closed."),
    "binary": ("Dasturda xotira xatosi bo'lsa, undan hujumda foydalanish osonlashadi.", "Если в программе есть ошибка памяти, её проще использовать для атаки.", "If the program has a memory bug, it is easier to attack."),
    "sign": ("Tizim dasturni ochmasligi yoki uni birov almashtirib qo'yganini bilib bo'lmasligi mumkin.", "Система может не открыть программу, а её подмену будет трудно заметить.",
             "The system may refuse to open the program, and a swapped copy would be hard to notice."),
    "image": ("Hujumchi konteynerga kirsa, unga keragidan ko'p huquq tegishi mumkin.", "Если злоумышленник попадёт в контейнер, он может получить лишние права.", "An attacker inside the container could get more rights than needed."),
    "files": ("Loyiha og'irlashishi va kerakli fayl topilmay qolishi mumkin.", "Проект может разрастись, а нужный файл не найдётся.", "The project may grow heavy, and a needed file may be missing."),
    "page": ("Foydalanuvchi buzuq yoki bo'sh sahifani ko'rishi mumkin.", "Пользователь может увидеть сломанную или пустую страницу.", "Users may see a broken or empty page."),
    "rfc": ("Boshqa tizimlar bilan ulanish uzilishi yoki himoya zaiflashishi mumkin.", "Связь с другими системами может нарушиться, а защита ослабнуть.", "Links with other systems could break, or protection could get weaker."),
    "deps": ("Hujumchi hammaga ma'lum zaiflikdan foydalanishi mumkin.", "Злоумышленник может использовать уже известную уязвимость.", "An attacker could use a publicly known weakness."),
    "a11y": ("Ko'zi ojiz yoki sichqonchasiz ishlaydigan odam sahifadan foydalana olmasligi mumkin.", "Незрячий человек или тот, кто работает без мыши, может не справиться со страницей.",
             "People who cannot see well or do not use a mouse may not be able to use the page."),
    "static": ("Shu qator ish paytida xato berishi yoki kutilmagan natija chiqarishi mumkin.", "Эта строка может дать сбой или неожиданный результат в работе.", "This line could fail or give an unexpected result at run time."),
    "app": ("Do'kon ilovani qaytarishi yoki undagi ma'lumot himoyasiz qolishi mumkin.", "Магазин может отклонить приложение, или данные в нём останутся без защиты.", "The store may reject the app, or its data may be left unprotected."),
    "api": ("Ilova server javobini tushunmay, xato ko'rsatishi yoki noto'g'ri ma'lumot chiqarishi mumkin.", "Приложение может не понять ответ сервера и показать ошибку или неверные данные.",
            "The app may not understand the server and show an error or wrong data."),
    "authz": ("Bir foydalanuvchi boshqasining ma'lumotini ko'rishi yoki o'zgartirishi mumkin.", "Один пользователь может увидеть или изменить данные другого.", "One user could see or change another user's data."),
    "infra": ("Hujumchi serverga kirishi yoki undan kengroq huquq olishi mumkin.", "Злоумышленник может попасть на сервер или получить на нём больше прав.", "An attacker could get into the server or gain more rights on it."),
    "license": ("Paket egasi huquqiy da'vo qilishi yoki kodni ochishni talab qilishi mumkin.", "Автор пакета может предъявить претензию или потребовать открыть код.",
                "The package owner could make a legal claim or require you to open your code."),
    "speed": ("Foydalanuvchi kutmasdan sahifani yopib ketishi mumkin.", "Пользователь может не дождаться и закрыть страницу.", "Users may close the page before it opens."),
    "migration": ("Ma'lumot yo'qolishi yoki yangilanish paytida baza qulflanib, xizmat to'xtashi mumkin.", "Можно потерять данные, или база заблокируется при обновлении и сервис остановится.",
                  "Data could be lost, or the database could lock during the update and stop the service."),
    "weaktest": ("Shu joyda xato paydo bo'lsa, testlar uni sezmay o'tkazib yuborishi mumkin.", "Если здесь появится ошибка, тесты могут её не заметить.", "If a bug appears here, the tests may miss it."),
    "flaky": ("Haqiqiy xato ham «yana o'sha test» deb e'tiborsiz qolishi mumkin.", "Настоящую ошибку могут принять за случайный сбой и пропустить.", "A real bug could be taken for a random failure and ignored."),
    "build": ("Shu modulda xato bo'lsa, hozir bilinmaydi.", "Если в этой части есть ошибки, сейчас их не видно.", "If this part has bugs, they cannot be seen now."),
    "test": ("Shu test tekshirgan vazifa foydalanuvchida noto'g'ri ishlashi mumkin.", "Функция, которую проверяет тест, может неверно работать у пользователя.", "The function this test covers may work wrongly for users."),
    "test.unit": ("Shu bo'lak noto'g'ri hisoblashi yoki noto'g'ri qaror qilishi, unga tayangan joylar ham buzilishi mumkin.", "Эта часть может неверно считать или решать, и сломается всё, что на неё опирается.",
                  "This part could calculate or decide wrongly, and whatever relies on it could break too."),
    "test.joint": ("Qismlar bir-birini tushunmay, ma'lumot yo'qolishi yoki noto'g'ri saqlanishi mumkin.", "Части системы могут не понять друг друга, и данные потеряются или сохранятся неверно.",
                   "Parts may not understand each other, and data could be lost or saved wrongly."),
    "test.ui": ("Foydalanuvchi buzuq ekranni ko'rishi yoki tugma ishlamasligi mumkin.", "Пользователь может увидеть сломанный экран или нерабочую кнопку.", "Users may see a broken screen or a button that does not work."),
    "test.e2e": ("Foydalanuvchi ishini oxiriga yetkaza olmasligi mumkin.", "Пользователь может не довести своё действие до конца.", "Users may not be able to finish what they came to do."),
}


def risk(t: str, lang: str, level: str = "") -> str:
    """Tuzatilmasa nima bo'lishi mumkin; yiqilgan test uchun — darajasiga qarab."""
    return RISK.get(f"{t}.{level}" if level else t, RISK[t])[LANGS.index(lang)]
