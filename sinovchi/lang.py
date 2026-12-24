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
    "numbers": ("Jami {all} ta tekshiruv bajarildi, {ok} tasi o'tdi", "Всего проверок: {all}, пройдено: {ok}", "Checks in total: {all}, passed: {ok}"),
    "numbers.bad": (", {n} tasi yiqildi", ", с ошибкой: {n}", ", failed: {n}"),
    "numbers.skip": (", {n} tasi o'tkazildi yoki ogohlantirish berdi", ", пропущено или с предупреждением: {n}", ", skipped or with a warning: {n}"),
    "kinds.bad": ("Muammo shu yo'nalishlarda: {list}.", "Проблемы здесь: {list}.", "Problems were found in: {list}."),
    "kinds.ok": ("{n} xil tekshiruv o'tkazildi: {list}.", "Что проверено: {list}.", "What was checked: {list}."),
    "broken": ("{title}: {kind}. Tafsiloti ekranda.", "{title}: {kind}. Подробности на экране.", "{title}: {kind}. Details are on screen."),
    "problem": ("{i}-muammo: {title}. {todo}", "Проблема {i}: {title}. {todo}", "Problem {i}: {title}. {todo}"),
    "more": ("Yana {n} xil muammo hisobotda.", "Остальное в отчёте, ещё видов проблем: {n}.", "The report lists more kinds of problems: {n}."),
    "warn": ("Bundan tashqari {n} ta ogohlantirish bor. Ular chiqarishni to'smaydi, lekin ko'rib chiqing.",
             "Кроме того, предупреждений: {n}. Выпуску они не мешают, но посмотрите их.",
             "There are also warnings: {n}. They do not block the release, but please review them."),
    "shots": ("Tekshiruv paytida olingan ekran ko'rinishlari.", "Снимки экрана, сделанные во время проверки.", "Screenshots taken during the check."),
    "reg.new": ("Oldingi yugurishga nisbatan yangi xatolar: {n}", "По сравнению с прошлым запуском новых ошибок: {n}", "New failures since the previous run: {n}"),
    "reg.none": ("Oldingi yugurishga nisbatan yangi xato yo'q", "По сравнению с прошлым запуском новых ошибок нет", "No new failures since the previous run"),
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
    "l.result": ("Natija", "Результат", "Result"), "l.all": ("Jami", "Всего", "Total"), "l.ok": ("O'tdi", "Пройдено", "Passed"),
    "l.bad": ("Yiqildi", "Ошибки", "Failed"), "l.skip": ("Ogohlantirish, o'tkazilgan", "Предупреждения, пропуски", "Warnings, skipped"),
    "l.kinds": ("Nimalar tekshirildi", "Что проверено", "What was checked"), "l.warn": ("Ogohlantirishlar", "Предупреждения", "Warnings"),
    "l.more": ("yana {n} ta, hisobotda", "ещё {n}, в отчёте", "{n} more in the report"),
    "l.prev": ("Oldingi yugurish bilan", "По сравнению с прошлым запуском", "Compared with the previous run"),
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
    "p.prev.stop": ("Oldin yurgan, bu safar yurmagan testlar", "Раньше выполнялись, в этот раз нет", "Ran before, did not run this time"),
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
    "build": (("Kod yig'ilmadi, shu to'plamning testlari yurmadi", "Ko'rsatilgan qatorni tuzating va qayta tekshiring: ortida yiqilgan testlar yashiringan bo'lishi mumkin."),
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
