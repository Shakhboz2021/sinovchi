# Sinovçi

QA vositasi: loyihadagi mavjud test to'plamlarini (JUnit, Gradle/Maven, `flutter test` va boshqalar) bitta buyruq bilan yuritadi,
natijani yagona formatga (`results.json`) keltiradi va xulosa beradi. Tashqi paketsiz, Python 3.11+.

Vosita tekshirilayotgan repo'ga hech narsa yozmaydi:
- konfiguratsiya — `~/.config/sinovchi/projects/<loyiha>.toml`;
- natijalar — `~/.local/share/sinovchi/runs/<loyiha>/<vaqt>/` (`results.json`, `logs/`, `junit/`);
- loglar va xabarlardagi shaxsiy ma'lumot (telefon, karta, PINFL, pasport, pochta, token) niqoblanadi;
- run'dan keyin repo'da kuzatiladigan fayl o'zgargan bo'lsa, natija «error» bo'ladi.

## Boshlash
```bash
bin/sinovchi detect ~/code/backend ~/code/mobile      # nima topildi (faqat o'qiydi)
bin/sinovchi init ~/code/backend ~/code/mobile --name demo
bin/sinovchi run -p demo                               # hammasi
bin/sinovchi run -p demo -k be.unit                    # bitta tur
bin/sinovchi report -p demo                            # oxirgi run xulosasi
bin/sinovchi runs -p demo
bin/sinovchi clean -p demo --keep 20
```
Chiqish kodi: `0` — o'tdi, `1` — yiqilgan yoki xato bor, `2` — foydalanish/konfiguratsiya xatosi.

Har run'dan keyin natija papkasida `report.md` va `report.html` (o'zi yetarli, tashqi resurssiz) yoziladi:
xulosa («Chiqarish mumkinmi»), tur × repo jadvali, regressiya, xavfli joylar, yiqilgan testlar (golden rasmlari bilan).

## Istalgan narsani bir buyruqda

```bash
sinovchi test ~/Dev/loyiham          # papka, repo, git URL, zip/tar, apk/aab/ipa/.app, binary, oddiy fayl,
sinovchi test ./app.aab --video      # web yoki OpenAPI manzili, docker://image
```

Turi aniqlanadi, konfiguratsiya yoziladi, tekshiruvlar yuritiladi. Har qanday kirish kamida bazaviy tekshiruvlarni oladi:

| Tur | Nima tekshiriladi |
|---|---|
| `src.inventory` | fayllar soni, turlari, hajmi, bitta fayl uchun sha256, juda katta fayllar, uzilgan symlink |
| `src.secrets` | tokenlar, maxfiy kalitlar, URL ichidagi parol, PINFL/pasport/telefon/karta. Qiymat yozilmaydi — faqat joyi; `.env` ichi o'qilmaydi |
| `src.formats` | JSON, TOML, XML/plist, Python, bash, .mjs/.cjs sintaksisi; ZIP, PDF, rasm butunligi; git konflikt belgilari |
| `sec.infra` | Dockerfile, compose, Kubernetes, GitHub Actions: root, privileged, Docker soketi, ochiq sir va baza porti, begona amal |
| `src.license` | paketlar litsenziyasi (SPDX), GPL/AGPL ogohlantirishi, `sbom.cdx.json` (CycloneDX 1.6). Tarmoqqa chiqilmaydi |
| `db.migration` | DROP/TRUNCATE, WHERE'siz UPDATE/DELETE, DEFAULT'siz NOT NULL, qulflaydigan indeks, takror yoki o'zgartirilgan versiya |
| `web.perf` | LCP, CLS, FCP, TTFB, TBT: sekin 4G, 4x sekin protsessor, uch o'lchov medianasi |
| `bin.audit` | Mach-O/ELF/PE: arxitektura, PIE/NX/RELRO/ASLR, imzo, mahalliy kutubxonalar, ichidagi tokenlar |
| `image.audit` | Docker image: root, env va tarixdagi sirlar, portlar, hajm (image yo'q bo'lsa `docker pull`) |
| `web.smoke` | sahifa kompyuter va telefon o'lchamida: status, skript xatolari, sig'ishi, sarlavhalar, skrinshotlar |

Tekshirilayotgan dastur yoki konteyner ishga tushirilmaydi (loyihaning o'z testlaridan tashqari). Xato darajasidagi topilma
yiqitadi, ogohlantirish — yo'q (`fail_on = "warning"` bilan yiqitadi). Test va namuna fayllarida daraja bir pog'ona past.

Har run'da standart formatlar ham yoziladi: `junit.xml`, `findings.sarif`, `ctrf.json`.

### Avval o'rganish, keyin tanlash

`sinovchi study <narsa>` hech narsani ishga tushirmaydi: loyihani o'qiydi (tillar, freymvorklar, endpoint, ekran, testlar, testi yo'q
murakkab fayllar) va nimani test qilishni taklif qiladi — funksional, biznes logika, API, UI/UX, xavfsizlik (SAST, DAST), yuklama, sifat.
Har taklifning sababi va holati bor: hozir yuradi, nimadir kerak yoki test yozish kerak. Tanlangani: `sinovchi run -p <loyiha> -k <tur>`.

Natija `~/.local/share/sinovchi/profiles/<loyiha>/` da: `profile.json` va dasturchi yoki yordamchiga beriladigan `context.md`. Sinovçi ularni
hech qayerga yubormaydi. Fayl «testsiz» deyilishi uchun nomi mos test ham, uni bevosita ishlatadigan test ham topilmasligi kerak.

- `sec.sast` — xavfli kod naqshlari (TLS, SQL, buyruq, XSS, kripto …); oqim tahlili emas, topilmani odam ko'radi.
- `sec.dast` — web stendga faqat GET: ochiq `.git`/`.env`/actuator, CORS, cookie bayroqlari. Faqat `allowed_hosts`, sukut bo'yicha o'chiq.
- API uchun DAST (401/403/IDOR) — `be.security`.

### Natijani topshirish

Har run papkasida ikki xil tayyor hisobot bo'ladi:

- `summary.uz.html`, `summary.ru.html`, `summary.en.html` — **odam uchun**: nima topildi, nima qilish kerak, qayerda. Bitta faylning o'zi yetarli.
- `fix.md` — **kod yordamchisi uchun**: guruhlangan muammolar (fayl:qator, xabar), qoidalar, qayta tekshirish buyruqlari.

To'liq texnik ma'lumot — `report.html` va `results.json`. Hech narsa avtomatik yuborilmaydi.

### Kod yordamchisiga ulash

`sinovchi connect` to'rtta mashhur yordamchi, yana bir muharrir va lokal modellar uchun tayyor buyruq beradi; uni bir marta bajarasiz. O'zi begona
sozlamaga yozmaydi. Shundan keyin yordamchiga «Sinovçi nima topdi?» deyish yetadi: natijani o'zi so'raydi va tuzatgach qayta tekshirtiradi.

Ulanish bitta — `sinovchi mcp` (MCP, stdio; 2024-11-05 dan 2026-07-28 gacha versiyalar), shuning uchun MCP'ni tushunadigan boshqa vosita ham ishlaydi:

| Asbob | Vazifasi |
|---|---|
| `get_problems` | oxirgi natija: nima, qayerda, nima qilish kerak; hajmi cheklangan, qolgani `skip` bilan |
| `get_context`, `get_impact` | loyiha xaritasi; faylni o'zgartirsa nimaga ta'sir qiladi |
| `run_checks`, `run_status` | tekshiruvni boshlash (darhol qaytadi) va holati |
| `list_projects` | loyihalar |

Kodni tuzatadigan yoki topilmani yopadigan asbob yo'q. Asbob chaqira olmaydigan kichik lokal model uchun: `sinovchi brief -p <loyiha> --chars 4000`.
Sinovçi o'zi hech narsa yubormaydi, lekin bulutdagi yordamchi o'qigan natijasini o'z xizmatiga yuboradi; lokal modelda u kompyuterda qoladi.

### Ovozli video xulosa

Raqamlar aralashtirilmaydi (video va odam sahifasida): loyihaning o'z testlari darajasi bo'yicha (unit, integratsion va API, UI, E2E), yurmaganlari alohida;
qoida tekshiruvlari topilma soni va standarti bilan (CWE, OWASP, MASVS, WCAG, RFC). Har muammoda tuzatilmasa nima bo'lishi mumkinligi aytiladi.
Daraja to'plam turidan olinadi: unit to'plami ichidagi boshqa xil test ham unit deb sanaladi.

`sinovchi video -p <loyiha>` (yoki `run`/`test` da `--video`) uch tilda video yasaydi: `summary.mp4` (uz), `summary.ru.mp4`,
`summary.en.mp4`; bittasi kerak bo'lsa — `--lang ru`. Slaydlarni Playwright chizadi, ovoz: o'zbekcha — Gapiring v2 (gapi.uz; kod MIT,
model CC BY 4.0), ruscha va inglizcha — macOS ovozlari (`tts.toml` da `voice_ru`, `voice_en` bilan almashtiriladi). Hammasi shu
kompyuterda. mp4 yig'ish — faqat macOS.

```bash
sinovchi tools install playwright
sinovchi tools link gapiring --model <gapiring-v2 papkasi> --python <venv>/bin/python --voice m1
```

O'zbekcha ovoz atamalarni (run, OWASP, API) inglizcha talaffuzda o'qiydi: ro'yxat `sinovchi/native/say.uz.tsv` da. Biror so'z noto'g'ri eshitilsa,
`~/.config/sinovchi/say.uz.tsv` ga «atama, tab, talaffuz» qatorini qo'shing; subtitrda atamaning o'zi qoladi.

Gapiring Python'ida `numpy`, `soundfile`, `onnxruntime` va `tokenizers` kerak; ulashda to'rttasi ham tekshiriladi. `tokenizers` 1.0.1 da
`Tokenizer.encode` yo'q va sintez «no attribute 'encode'» xatosi bilan yiqiladi, shuning uchun: `<venv>/bin/python -m pip install "tokenizers<0.23"`.

Gapiring ulanmagan bo'lsa, video subtitrli va ovozsiz chiqadi.

## Regressiya
Har run bazaga solishtiriladi: qadalgan baza bo'lsa — u bilan, aks holda turlari mos keladigan eng yangi oldingi run bilan.
Natijada yangi yiqilgan, tuzalgan, hali yiqilgan va beqaror testlar ajratiladi.
```bash
bin/sinovchi diff -p demo                 # oxirgi ikki run
bin/sinovchi baseline -p demo set latest  # joriy holatni baza qilib qadash (clean uni o'chirmaydi)
bin/sinovchi baseline -p demo clear
```
Statik topilma («qoida @ fayl:qator») yo'qolsa va tekshiruv bajarilgan bo'lsa — tuzalgan hisoblanadi. Oddiy test yo'qolsa — o'chirilgan.
Oldin yurgan test endi o'tkazib yuborilsa — «endi yurmagan»: tuzalgan hisoblanmaydi va xulosa «Shartli» bo'ladi.

### Bu xato emas
Noto'g'ri topilma sababi bilan yopiladi: chiqarishni to'smaydi, keyingi run'larda ham yopiq turadi, hisobotda sababi ko'rinadi.
```bash
bin/sinovchi dismiss -p demo "tls-tekshiruvsiz @ dev/stub.py:12" --reason "ichki sinov stendi"
bin/sinovchi dismiss -p demo                                   # belgilanganlar ro'yxati
bin/sinovchi dismiss -p demo "tls-tekshiruvsiz @ dev/stub.py:12" --undo # qaytarish
```
Bitta belgi bitta topilmaga ketadi va xabari aynan mos bo'lishi kerak: yangisi yoki o'zgargani yana chiqadi. Yiqilgan testni yopib bo'lmaydi.
Belgilar `~/.config/sinovchi/projects/<nom>.dismissed.json` da, tekshirilayotgan repoga yozilmaydi.

`rerun = true` bo'lgan turda yiqilgan testlar bir marta qayta yuritiladi (Flutter'da faqat yiqilgan fayllar);
ikkinchi urinishda o'tganlari «beqaror» (flaky) deb belgilanadi.

## Standartlar
Har xavfsizlik topilmasida tan olingan raqam turadi (masalan `CWE-295`, `A07:2025`), hisobotda esa har standartning har bandi:
muammo topildi, qisman tekshirildi, bu safar tekshirilmadi yoki avtomatik tekshiruv yo'q.
```bash
bin/sinovchi standards -p demo          # oxirgi run; --all — hamma bandlar, --json
```
| Standart | Versiya | Nima tekshiradi |
|---|---|---|
| OWASP Top 10 | 2025 | `sec.sast`, `sec.deps`, `src.secrets`, `sec.dast`, `be.security`; bandlar CWE'dan OWASP'ning o'z ro'yxati bo'yicha |
| OWASP API Security Top 10 | 2023 | `be.security` |
| OWASP MASVS | 2.1.0 | `app.audit`; mobil loyihada `sec.sast` va `src.secrets` ham |
| CIS Docker Benchmark | 1.6.0, 4 va 5-bo'lim | `sec.infra` (Kubernetes uchun Pod Security Standards ham) |
| WCAG (A, AA) | 2.2 | `web.smoke`, axe-core bilan: A buzilgan — yiqildi, AA — ogohlantirish |
| IETF RFC | 22 ta, 2026 | `sec.dast` (TLS, sertifikat, HSTS, cookie, HTTP, security.txt), `be.security` (401, JWT, 429), `be.api` (sana, UUID, URI, JSON), `sec.sast`, `src.formats` |
| CWE Top 25 | 2026 | yuqoridagilarning hammasi |
| ISO/IEC 25010 | 2023 | tur qaysi sifat xususiyatini tekshirishi |

Bu muvofiqlik sertifikati emas: avtomatik tekshiruv bandning bir qismini ko'radi. SAST faqat qoidasi bor tillarni qamragan hisoblanadi.
RFC'da xavfli buzilish yiqitadi (TLS 1.0/1.1, eskirgan yoki begona nomli sertifikat, imzosiz JWT qabul qilinishi), qolgani ogohlantirish.
JWT tekshiruvi token nusxasini imzosiz qilib, bitta GET so'rov bilan stendga yuboradi; token hisobotga yozilmaydi.
Fayllar: `standards.{uz,ru,en}.html`; `findings.sarif` da `external/cwe/cwe-N` yorliqlari. Tashqi vosita SARIF'idagi CWE ham o'qiladi.
Plagin `ctx.covers += ["CWE-89"]` va `Case(refs=["CWE-89"])` bilan o'z bandlarini qo'shadi.

### `.sinovchi` — loyiha xaritasi
O'rganilgan har loyiha ildizida `.sinovchi/` paydo bo'ladi (o'zini git'dan yashiradi). Boshqa narsalar uchun — yonida bitta `<nom>.sinovchi`
fayli; sayt, image va git repo ichidagi fayl uchun u `~/.local/share/sinovchi/profiles/<loyiha>/` da.

| Fayl | Ichida |
|---|---|
| `context.md` | yordamchi uchun: tuzilish, tayanch fayllar, o'zgarish, uning ta'siri va tegishli testlar |
| `last-run.md` | oxirgi tekshiruv xulosasi va yiqilganlar |
| `index.json` | fayllar belgisi va har fayldan o'rganilgani |

- Git ko'rmaydigan fayllar ham kuzatiladi (`local.properties`, generatsiya qilingan kod); `build`, `Pods`, `node_modules` kabi yig'ma papkalar — yo'q.
- Mazmuni o'zgargan fayl qayta o'qiladi, qolgani xaritadan olinadi. Git shart emas. `.env` ochilmaydi, faqat hajmi va vaqti kuzatiladi.
- Bog'lanish importlardan olinadi (Dart, Python, JS/TS, Java, Kotlin), Swift'da — modul va tur nomlaridan. API, DI, refleksiya va native chaqiruv ko'rinmaydi.
- Begona yoki o'zgartirilgan `index.json` ga ishonilmaydi: hammasi qayta o'rganiladi. Ichidagi hech narsa ishga tushirilmaydi.

```
sinovchi map -p <loyiha>                      # xarita va o'zgarish
sinovchi map -p <loyiha> --impact lib/a.dart  # shu fayl nimaga ta'sir qiladi
sinovchi map -p <loyiha> --export nom         # nom.sinovchi: boshqaga berish uchun (git ko'rmaydigan fayllarsiz)
sinovchi run -p <loyiha> --changed            # faqat ta'sirlangan testlar
```

`run --changed` flutter, pytest, unittest, jest va vitest'da ishlaydi. Dinamik import qiladigan fayl hamma kodga bog'liq deb olinadi. Asos — shu turning oxirgi to'liq run'i; o'sha paytda yiqilgan testlar ham yuradi.
Sozlama, manifest, resurs o'zgargan yoki bog'lanish noaniq bo'lsa — to'liq yuradi va sababini aytadi. Reliz oldidan to'liq yuriting.

Ro'yxatdan chiqarilgan loyiha qayta qo'shilsa, sozlamasi tiklanadi; fayllar o'zgargan bo'lsa, yangi aniqlangan turlar qo'shiladi.
To'liq qayta o'rganish: `sinovchi study -p <loyiha>`.

### Har commit alohida
```
sinovchi commit -p <loyiha> [<sha>]   # bitta commit (sukut: HEAD); chiqish kodi: 0 buzmadi, 1 buzdi, 3 tekshirilmagan
sinovchi watch -p <loyiha>            # yangi commit'larni kuzatib, har birini tartib bilan tekshiradi
sinovchi commits -p <loyiha>          # hukmlar ro'yxati
```
Commit vaqtinchalik toza nusxada yuradi va ota commit bilan solishtiriladi. Papka, indeks va `.git` o'zgarmaydi, saqlanmagan o'zgarish natijaga ta'sir qilmaydi.

- **buzdi** — yangi yiqilgan test yoki yangi topilma bor. Yiqilgan testlar bir marta qayta yuradi: o'tsa, «beqaror».
- **tekshirilmagan** — run tugamadi, ota commit yo'q, test yurmadi yoki o'zgargan satr testda yurgani ko'rinmadi (fayl va satr raqami aytiladi).
- **buzmadi** — qolgan holat. Satr yurgani natijasi to'g'ri ekanini bildirmaydi: buni `test.mutation` ko'rsatadi.

Satrlar Python 3.12+, Go, Ruby, Rust (`rustc` bilan bir xil versiyali `llvm-cov` kerak), Jest, Vitest (`@vitest/coverage-v8` kerak) va `node --test` / Mocha bilan yurgan
oddiy JS'da o'lchanadi; hech narsa o'rnatilmaydi. O'lchab bo'lmasa sababi aytiladi va importlarga qaraladi: o'zgargan faylga test bog'lanmagan yoki bu tilda buni
bilib bo'lmasa — «tekshirilmagan». O'chirilgan satr o'lchanmaydi.

`node_modules` papkangizdan toza nusxaga copy-on-write bilan ko'chiriladi, asl papkaga yozilmaydi. Shart: `package.json` dagi paketlar va lock fayl commit'dagi bilan bir xil
bo'lsin; aks holda «tekshirilmagan», sababi bilan. Git'da yo'q boshqa narsalar (`.env`) ko'chirilmaydi, nomi aytiladi. Muhitga `pip install -e` bilan ulangan loyihada
test asl papkadagi kodni yuklashi mumkin: bunday joyda hukmga ishonmang. Loyihada bir nechta git repo bo'lsa, `-r <repo>` bilan tanlanadi.
Commit'dagi kod shu kompyuterda yuradi, shuning uchun begona branch'ni kuzatmang.

### Testlarning o'zi ishonchlimi
Sukut bo'yicha o'chiq (sekin), tanlansa yuradi: `sinovchi run -p <loyiha> -k test.mutation`.

- `test.mutation` — kod **nusxada** ataylab buziladi (`<` → `<=`, `and` → `or` …). Testlar sezmagan har joy ogohlantirish. Nusxa macOS
  `sandbox-exec` ichida yuradi: tashqariga yozish, internet va begona jarayonlar yopiq. Himoya bo'lmagan tizimda va Xcode loyihasida yurmaydi.
- `test.coverage` — Python 3.12+, Jest/Vitest, Flutter, Go, SwiftPM, Xcode, JaCoCo. 8 va undan ko'p shartli fayl yarmidan kam yursa — ogohlantirish.
- `test.flaky` — testlar 5 marta yuritiladi, goh o'tib goh yiqilgani topiladi. Doim yiqiladigani beqaror emas.
```toml
[kinds."test.mutation".options]
minutes = 10        # vaqt chegarasi
max = 40            # nechta joy buziladi
min = 80            # sezgirlik bundan past bo'lsa yiqiladi (test.coverage da ham bor)
[kinds."src.license".options]
deny = ["AGPL-*"]   # yoki allow = ["MIT", "Apache-2.0"]
```
Xcode loyihasi (`.xcodeproj`, `.xcworkspace`) `mob.unit` bo'lib aniqlanadi: XCTest va Swift Testing. Faqat yopiq turgan simulyator olinadi, navbat bilan ishlatiladi va oxirida yopiladi.
UI testlar yuritilmaydi: ular ilovani haqiqiy serverga ulashi mumkin.

### Tashqi paketlar (`sec.deps`)
Qulf fayllaridagi (npm, yarn, pnpm, pub, PyPI, Cargo, Go, Composer, RubyGems, NuGet, Gradle) va `pom.xml` / `build.gradle` dagi aniq
versiyalar ochiq [OSV](https://osv.dev) bazasidan so'raladi. CRITICAL, HIGH va zararli paket yiqitadi, qolgani ogohlantirish.
**Tashqariga faqat ekotizim, paket nomi va versiyasi ketadi**, u ham faqat run'da. Ichki reyestr, git, lokal va o'z guruhidagi
paketlar yuborilmaydi. Yana yashirish yoki o'chirish:
```toml
[kinds."sec.deps"]
driver = "deps"
repo = ""
# enabled = false                         # umuman yubormaslik (yoki SINOVCHI_OFFLINE=1)
[kinds."sec.deps".options]
private = ["uz.misol.*", "@misol/*"]      # bu nomlar yuborilmaydi
mirrors = ["nexus.misol.uz"]              # ochiq reyestrning nusxasi: undagi paketlar ochiq deb olinadi
```
Versiyasini Spring BOM boshqaradigan Maven paketlari ko'rinmaydi, soni ogohlantirishda aytiladi.

axe-core (MPL-2.0) repo'ga qo'shilmagan, `sinovchi tools install playwright` uni Sinovçi papkasiga o'rnatadi. Ro'yxatlar: `sinovchi/standards.json`.

## Konfiguratsiya
```toml
[project]
name = "demo"

[repos.backend]
path = "/home/me/code/backend"
stack = "gradle"            # gradle | maven | flutter | web | other

[kinds."be.unit"]
repo = "backend"
cmd = ["./gradlew", "test"]                       # shell'siz, argv
reports = ["**/build/test-results/test/*.xml"]    # JUnit XML (faqat shu run'da yozilganlari)
timeout = 1800

[kinds."mob.static"]
repo = "mobile"
cmd = ["flutter", "analyze"]
parser = "exit"             # natija — chiqish kodi bo'yicha

[retention]
keep_runs = 50

[safety]
allowed_hosts = ["localhost", "127.0.0.1", "::1"]
```
Test turlari: `sinovchi kinds`.

### Flutter
```toml
[kinds."mob.unit"]                 # mob.widget, mob.golden — xuddi shunday
repo = "mobile"
cmd = ["flutter", "test", "--machine"]
parser = "flutter"                 # test fayllari turiga qarab ajratiladi: testWidgets → widget,
                                   # matchesGoldenFile → golden, qolgani → unit (options.select bilan o'zgartiriladi)

[kinds."mob.static"]
repo = "mobile"
cmd = ["dart", "analyze", "--format=machine"]
parser = "dart-analyze"

[kinds."mob.i18n"]
repo = "mobile"
driver = "i18n"                    # ARB kalitlari, bo'sh/tarjima qilinmagan qiymat, placeholder, kodda qattiq matn
options = { allow_same = ["appName"], exclude = ["lib/dev/**"] }
```
Golden farq rasmlari (`test/failures/*.png`) repo'dan natija papkasiga ko'chiriladi va yiqilgan testga biriktiriladi.

### Python

`pyproject.toml`, `setup.py`, `requirements*.txt` yoki `tests/test_*.py` bo'lsa — stack `python`, tur `be.unit`:

```toml
[kinds."be.unit"]
repo = "api"
cmd = ["python3", "-m", "unittest", "discover", "-s", "tests", "-v"]   # parser = "unittest"
# pytest bo'lsa: ["python3", "-m", "pytest", "-v", "-rfE", "-p", "no:cacheprovider"], parser = "pytest"
parser = "unittest"
env = { PYTHONDONTWRITEBYTECODE = "1" }
```

Natija `-v` chiqishidan o'qiladi (hisobot fayli yozilmaydi, `__pycache__` va `.pytest_cache` qoldirilmaydi).
pytest — `pytest.ini`, `conftest.py`, `[tool.pytest…]` yoki bog'liqliklarda `pytest` bo'lsa; repo'da `.venv` bo'lsa, o'sha interpretator.

### Node va Go

`package.json` — stek `node`. Hudud bog'liqliklardan: react/vue/svelte/angular/next… bo'lsa `web.*`, aks holda `be.*`.

```toml
[kinds."web.unit"]
repo = "web"
cmd = ["pnpm", "exec", "vitest", "run", "--reporter=json"]   # jest: ["npx", "--no-install", "jest", "--json", "--ci"]
parser = "jest-json"                                          # natija logdan; boshqa runner — `npm test`, parser = "exit"
requires = ["node_modules"]       # PHP uchun "vendor"; bog'liqliklar o'rnatilmagan bo'lsa — «error»; Sinovçi o'zi o'rnatmaydi

[kinds."web.static"]
repo = "web"
cmd = ["pnpm", "exec", "eslint", "-f", "json", "."]
parser = "eslint"
requires = ["node_modules"]
```

`go.mod` — stek `go`: `be.unit` (`go test -json ./...`, parser `go-test`; kompilyatsiya xatosi — paket bo'yicha «error»)
va `be.static` (`go vet ./...`).

### Rust, .NET, Swift

| Belgi | Tur | Buyruq | Parser |
|---|---|---|---|
| `Cargo.toml` | `be.unit` | `cargo test --no-fail-fast` | `cargo` — logdan; kompilyatsiya xatosi crate bo'yicha «error» |
| `Cargo.toml` | `be.static` | `cargo clippy --all-targets --message-format=json` | `clippy` — logdan |
| `*.sln`, `*.csproj` | `be.unit` | `dotnet test --logger trx` | `trx` — `**/TestResults/*.trx` |
| `Package.swift` | `be.unit`, faqat iOS paketi — `mob.unit` | `swift test --parallel --xunit-output .build/sinovchi-xunit.xml`; faqat iOS paketi — `xcodebuild test -scheme <Nom>-Package` | `swift` — JUnit + XCTest log'idan sabab; `xcodebuild` |

`target/`, `TestResults/`, `.build/` `.gitignore` da bo'lmasa — natija «error» (repo'da iz qoldi).

### PHP, Ruby, C/C++, Elixir, Deno, Scala, Terraform, Django

| Belgi | Tur | Buyruq | Parser |
|---|---|---|---|
| `composer.json` | `be.unit` | `vendor/bin/phpunit` yoki `vendor/bin/pest` | JUnit |
| `composer.json` + PHPStan yoki Larastan | `be.static` | `vendor/bin/phpstan analyse` | `phpstan` |
| `Gemfile` + `spec/` | `be.unit` | `bundle exec rspec` | `rspec` |
| `Gemfile` + `bin/rails`, `test/` | `be.unit` | `bin/rails test -v` | `minitest` |
| `Gemfile` + RuboCop yoki Standard | `be.static` | `bundle exec rubocop` yoki `standardrb` | `rubocop` |
| `CMakeLists.txt`, ichida testlar bor | `be.unit` | `cmake`, so'ng `ctest` (3.21+) | JUnit |
| `mix.exs` | `be.unit`, `be.static` | `mix test --trace`, `mix format --check-formatted` | `mix-test`, `exit` |
| `deno.json` | `be.unit`, `be.static` | `deno test -A`, `deno lint --json` | JUnit, `deno-lint` |
| `build.sbt` | `be.unit` | `sbt test` | JUnit |
| `*.tf` | `be.static` | `terraform fmt -check` | `exit` |
| `manage.py` (pytest sozlanmagan) | `be.unit` | `python3 manage.py test -v 2` | `unittest` |

`terraform test` qo'shilmaydi: u bulutda haqiqiy resurs ochishi mumkin.
Buyruqdagi `{out}` — har run uchun repo'dan tashqaridagi vaqtinchalik papka: hisobot va build shu yerga tushadi, repo'da iz qolmaydi.
Hisobot chiqmasa, natijada vositaning o'z sababi (birinchi kompilyator xatosi yoki oxirgi satr) ko'rinadi.

### Python statik tahlili

ruff sozlangan bo'lsa (`ruff.toml`, `[tool.ruff]` yoki bog'liqliklarda) — `be.static`:
`ruff check --output-format=json --no-cache .` (parser `ruff`; `.venv` dagi ruff afzal). mypy hali yo'q.

### Bir repo'da bir nechta stek, monorepo

`detect` repo'dagi barcha steklarni topadi; bir xil tur ikkinchi marta chiqsa kaliti `tur:stek` bo'ladi.
`init` 2 darajagacha ichki loyihalarni alohida repo qiladi (`<nom>-<papka>`); ildiz qamragan stek (Gradle/Maven
modullari, npm workspace'lari) ichkarida qayta olinmaydi. Bir tur bir nechta repo'da — `[kinds."be.unit:api"]`:
natijada tur `be.unit`, `-k be.unit` hammasini, `-k be.unit:api` faqat bittasini yuritadi.

### Statik tahlil
`parser` — `checkstyle`, `spotbugs`, `pmd` yoki `sarif`; `fail_on = "error"` (sukut) yoki `"warning"`.
Integratsion testlar Testcontainers ishlatsa: `requires = ["docker"]` — Docker ishlamasa natija «error» bo'ladi, «o'tdi» emas.

### API va xavfsizlik (ichki drayverlar)
Ishlab turgan servisga (faqat `allowed_hosts` dagi host'ga) OpenAPI asosida so'rovlar yuboriladi.
Tokenlar konfiguratsiyaga yozilmaydi — faqat muhit o'zgaruvchisi nomi.
```toml
[kinds."be.api"]
repo = "backend"
driver = "api"            # har operatsiya: status hujjatlanganmi, javob sxemaga mosmi

[kinds."be.security"]
repo = "backend"
driver = "security"       # 401, 403 (rol matritsasi), IDOR, 400, rate limit

[api]
spec = "http://localhost:8080/v3/api-docs"   # yoki JSON fayl yo'li
base_url = "http://localhost:8080"
user = "alice"            # contract va 400 tekshiruvlari shu foydalanuvchi nomidan
allow_writes = false      # POST/PUT/PATCH/DELETE faqat true bo'lsa
[api.params]
applicationId = "test-1"  # yo'l parametrlari uchun mavjud test qiymatlari

[security]
public = ["GET /actuator/health", "POST /auth/login"]
[security.users.alice]
role = "user"
token_env = "QA_TOKEN_ALICE"
[security.users.bob]
role = "user"
token_env = "QA_TOKEN_BOB"
[security.users.admin]
role = "admin"
token_env = "QA_TOKEN_ADMIN"
[security.matrix]
"* /api/admin/**" = ["admin"]
[[security.ownership]]              # IDOR: bob alice'ning obyektini ocha olmasligi kerak
op = "GET /api/applications/{applicationId}"
owner = "alice"
params = { applicationId = "test-1" }
[[security.rate_limit]]
op = "POST /auth/login"
limit = 10
body = '{"username": "probe", "password": "wrong"}'
```
Har qanday 5xx — yiqilish. OpenAPI'da `security` umuman e'lon qilinmagan bo'lsa, `public` dan tashqari hamma operatsiya himoyalangan deb olinadi.

## Istalgan sinov obyekti

`sinovchi init` ga papka emas, istalgan narsani berish mumkin — turini o'zi aniqlaydi (noaniq bo'lsa `--as <tur>`):

```
sinovchi init ~/Dev/shop/backend                      # papka (manba kodi)
sinovchi init https://github.com/acme/shop [--ref main] # git — Sinovçi papkasiga sayoz klon
sinovchi init ~/Downloads/shop-src.zip                # arxiv (.zip, .tar.gz) — xavfsiz ochiladi
sinovchi init https://staging.acme.uz                 # web → [web] base_url (web ssenariylari)
sinovchi init http://localhost:8080/v3/api-docs       # API → [api] base_url + spec
sinovchi init app-release.apk app.aab App.ipa Demo.app ./tool docker://acme/shop:1.2
sinovchi fetch -p shop                                # git/arxiv manbalarini yangilash
```

Git klon va ochilgan arxivlar `~/.local/share/sinovchi/sources/<loyiha>/` da turadi; manba joyiga `.sinovchi` dan boshqa hech narsa yozilmaydi,
klon o'chib ketsa `run` uni qayta oladi. Manzilda login/parol bo'lsa rad etiladi (git'ning o'z sozlamasi ishlatiladi).
Web/API host'i `allowed_hosts` ga qo'shiladi — faqat dev/test stend bering.
Ilova (`apk`, `aab`, `ipa`, `ios-app`), binary va Docker image `[targets]` ga yoziladi. Binary va image tekshiruvlari
(CLI ssenariylari, Docker), emulator/simulator'da smoke keyingi bosqichlarda.

### Ilova auditi (`app.audit`)

Ilova obyekti bo'lsa `init` `[kinds."app.audit"]` ni qo'shadi (`repo = ""` — barcha ilovalar; yoki bitta target nomi).
Ilova ishga tushirilmaydi — faylning o'zi o'qiladi (faqat stdlib, tashqi vosita kerak emas):

- **Android** (apk — binary XML manifest, aab — protobuf manifest): `debuggable`, `allowBackup`, `usesCleartextTraffic`,
  ruxsatsiz ochiq (exported) provider/service/receiver/activity, xavfli ruxsatlar, past `targetSdkVersion`
  (`options.min_target_sdk`, sukut 34), v1 imzo bor-yo'qligi;
- **iOS** (ipa, simulator `.app`): ATS o'chirilgani va istisnolar, bo'sh yoki namuna `NS…UsageDescription`, URL sxemalari,
  `embedded.mobileprovision` — `get-task-allow` (debug imzo), qurilmalar ro'yxati, muddat;
- **ichidagi fayllar**: maxfiy kalitlar (AWS, Google API, Slack, Stripe live, private key), ichki/test manzillar
  (localhost, 10.x, 192.168.x, staging, .local), shifrlanmagan `http://`, matn fayllarida shaxsiy ma'lumot naqshlari;
- hajm va eng katta fayllar.

Og'irlik: yuqori → testni yiqitadi; `fail_on = "warning"` bo'lsa o'rta ham yiqitadi; qolganlari ogohlantirish (skipped).
Topilgan sir hisobotga yozilmaydi — faqat turi va fayl nomi.

## Plaginlar

Steklar (aniqlash), parser'lar, ichki tekshiruvlar va hisobot eksporti — plaginlar. Ichkilari `sinovchi/plugins/*.toml`
da; o'zingiznikini `~/.config/sinovchi/plugins/` ga qo'ying (`<nom>.toml` yoki `<nom>/plugin.toml` + Python modul)
yoki `sinovchi.plugins` entry point'li paket sifatida o'rnating.

```toml
# ~/.config/sinovchi/plugins/zig.toml — faqat tavsif, kodsiz
[plugin]
name = "zig"
api = 1

[stack]
markers = ["build.zig"]

[stack.kinds."be.unit"]
cmd = ["zig", "build", "test"]
parser = "exit"
```

Kodli plagin (`<nom>/plugin.toml` + `module = "plugin.py"`) quyidagilarni berishi mumkin:

| Bo'lim | Funksiya | Qaytaradi |
|---|---|---|
| `[stack]` `function` | `detect(repo: Path)` | `{"kinds": {...}, "notes": [...]}` yoki `None` |
| `[parsers.X]` `source = "log"` | `fn(log_matni, repo)` | `produces = "tests"` → `[api.Case]`; `"findings"` → `[(daraja, qoida, joy, xabar)]` |
| `[parsers.X]` `source = "report"` | `fn(fayl: Path, repo)` | xuddi shunday (`reports` glob'idagi har fayl uchun) |
| `[checks.X]` | `fn(ctx: CheckContext)` | `(cases, xabar)` yoki `{"cases", "message", "status", "repo"}` |
| `[exporters.X]` | `fn(results: dict, run_dir: Path)` | — (xato run'ni buzmaydi) |
| `[kinds_catalog."hudud.nom"]` | — | yangi tur ID: `title`, `area` |

Check'dan foydalanish: `[kinds."be.license"] driver = "licenses"`. Plagin kodi faqat `from sinovchi import api`
(`api.Case`, `api.findings_to_cases`, `api.redact`) ga tayansin.

```bash
sinovchi plugins            # yuklanganlar: manba, nima beradi, ogohlantirishlar
sinovchi plugins check      # barchasini to'liq tekshirish (modul import, funksiyalar, tur/parser nomlari)
sinovchi plugins check ~/.config/sinovchi/plugins/zig.toml
SINOVCHI_PLUGINS=builtin sinovchi run …   # faqat ichki plaginlar (CI'da toza muhit)
```

Xavfsizlik: plagin — oddiy Python kod, siz o'rnatgan narsa. Tekshirilayotgan repo ichidagi plaginlar **hech qachon**
yuklanmaydi. Foydalanuvchi plagini ichki plagin nomini olsa, uni almashtiradi (ogohlantirish bilan); boshqa nom
to'qnashuvlari — xato, plagin yuklanmaydi. Buzuq plagin boshqalarga xalal bermaydi: sababi `plugins check` da.

## Qabul ssenariylari (`verify`)

Vazifa spec'idagi har qabul mezoni (`- [ ] **AC1** — …` yoki `- **AC1** …`) uchun TOML ssenariy yoziladi —
loyiha repo'sida emas, `~/.config/sinovchi/projects/<loyiha>/scenarios/<NNNN>/AC1.toml` da (repo'da iz qolmaydi).

```
sinovchi scenario init  -p demo --spec-file docs/specs/0042-….md [--type http|web]   # qoralamalar
sinovchi scenario check -p demo --spec-file docs/specs/0042-….md                     # ssenariysiz AC bormi
sinovchi verify -p demo --spec-file docs/specs/0042-….md [--no-regression]
```

```toml
ac = "AC2"
title = "Ariza yuboriladi"
type = "http"                       # backend: so'rov → javob, replay HTML bilan
[[steps]]
name = "Ariza yaratish"
request = { method = "POST", path = "/api/applications", user = "alice", json = { amount = 100 } }
expect = { status = 201, json = { "$.status" = "NEW" }, contains = ["id"], absent = ["Exception"] }
save = { id = "$.id" }              # keyingi qadamlarda {{id}}
```

`type = "web"` — brauzer ssenariysi, video bilan (`[web] base_url` kerak): har qadamda bitta amal —
`goto = "/login"`, `click = "text=Kirish"`, `fill = { selector = "#phone", value = "…" }`, `press`, `expect_text`, `expect_url`, `wait`.
Playwright paketi ham, brauzer ham Sinovçi'ning o'z papkasiga (`~/.local/share/sinovchi/tools`) o'rnatiladi, tizim keshi tozalansa ham qoladi:
`sinovchi tools install playwright` (internetdan yuklanadi, loyiha repo'lariga tegmaydi).
Boshqa joydagi modul — `SINOVCHI_PLAYWRIGHT=<yo'l>/node_modules/playwright`.

Har AC — `acceptance` suite'ida bitta holat: o'tdi / yiqildi / bajarib bo'lmadi (ssenariy yo'q, vosita yo'q, yozuvchi so'rov
`allow_writes = false` da). Har ssenariy uchun `media/acceptance/AC*.html` — qadamlar vaqt bo'yicha ochiladigan replay
(web'da video va skrinshotlar bilan). Ma'lumotlar faqat sintetik; javoblar va loglar redact'dan o'tadi.

## Integratsiya

Sinovçi o'zi alohida ishlaydi: Python 3.11+ dan boshqa hech narsa talab qilmaydi, hech qaysi platformani bilmaydi.
Tashqi tizimlar ikki shartnoma orqali ulanadi:

- **`results.json`** — `sinovchi/schema/results.schema.json` (sxema versiyasi `schema: 1`); CLI chiqish kodlari yuqorida;
- **`sinovchi.api`** — Python'dan ulanish uchun barqaror ochiq API (`API_VERSION = 1`): konfiguratsiya taklifi va yozish,
  run, verify, natijani o'qish, xulosa, HTML hisobot, ssenariylar. Ichki modullar shartnoma emas.

Tayyor integratsiyalar `adapters/` da, har biri faqat `sinovchi.api` ni ishlatadi (buni test tekshiradi) va yadro
ularsiz to'liq ishlaydi: Loyihaçi plagini — [`adapters/loyihachi/README.md`](adapters/loyihachi/README.md).

## Ishlab chiqish
```bash
python3 -m unittest discover -s tests -q
python3 scripts/scan.py
git config core.hooksPath scripts/hooks      # bir marta: push oldidan skaner o'zi yuradi
```
Tekshirilgan loyihalar ma'lumoti bu repo'ga tushmaydi: sozlama `~/.config/sinovchi`, natijalar `~/.local/share/sinovchi`, xarita esa loyihaning
o'z `.sinovchi` papkasida turadi (u o'zini git'dan yashiradi). Skaner ulangan loyihalar nomini shu kompyuterdagi sozlamadan olib, fayllar va hali
yuborilmagan commit'lardan qidiradi; topilsa, push to'xtaydi.
