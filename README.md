# Sinovçi

QA vositasi: loyihadagi mavjud test to'plamlarini (JUnit, Gradle/Maven, `flutter test` va boshqalar) bitta buyruq bilan yuritadi,
natijani yagona formatga (`results.json`) keltiradi va xulosa beradi. Tashqi paketsiz, Python 3.11+.

Vosita tekshirilayotgan repo'ga hech narsa yozmaydi:
- konfiguratsiya — `~/.config/sinovchi/projects/<loyiha>.toml`;
- natijalar — `~/.local/share/sinovchi/runs/<loyiha>/<vaqt>/` (`results.json`, `logs/`, `junit/`);
- loglar va xabarlardagi shaxsiy ma'lumot (telefon, karta, PINFL, pasport, pochta, token) niqoblanadi;
- yugurishdan keyin repo'da kuzatiladigan fayl o'zgargan bo'lsa, natija «error» bo'ladi.

## Boshlash
```bash
bin/sinovchi detect ~/code/backend ~/code/mobile      # nima topildi (faqat o'qiydi)
bin/sinovchi init ~/code/backend ~/code/mobile --name demo
bin/sinovchi run -p demo                               # hammasi
bin/sinovchi run -p demo -k be.unit                    # bitta tur
bin/sinovchi report -p demo                            # oxirgi yugurish xulosasi
bin/sinovchi runs -p demo
bin/sinovchi clean -p demo --keep 20
```
Chiqish kodi: `0` — o'tdi, `1` — yiqilgan yoki xato bor, `2` — foydalanish/konfiguratsiya xatosi.

Har yugurishdan keyin natija papkasida `report.md` va `report.html` (o'zi yetarli, tashqi resurssiz) yoziladi:
xulosa («Chiqarish mumkinmi»), tur × repo jadvali, regressiya, xavfli joylar, yiqilgan testlar (golden rasmlari bilan).

## Regressiya
Har yugurish bazaga solishtiriladi: qadalgan baza bo'lsa — u bilan, aks holda oldingi yugurish bilan.
Natijada yangi yiqilgan, tuzalgan, hali yiqilgan va beqaror testlar ajratiladi.
```bash
bin/sinovchi diff -p demo                 # oxirgi ikki yugurish
bin/sinovchi baseline -p demo set latest  # joriy holatni baza qilib qadash (clean uni o'chirmaydi)
bin/sinovchi baseline -p demo clear
```
`rerun = true` bo'lgan turda yiqilgan testlar bir marta qayta yuritiladi (Flutter'da faqat yiqilgan fayllar);
ikkinchi urinishda o'tganlari «beqaror» (flaky) deb belgilanadi.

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
reports = ["**/build/test-results/test/*.xml"]    # JUnit XML (faqat shu yugurishda yozilganlari)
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
Python statik tahlili (ruff/mypy) hali yo'q.

### Node va Go

`package.json` — stek `node`. Hudud bog'liqliklardan: react/vue/svelte/angular/next… bo'lsa `web.*`, aks holda `be.*`.

```toml
[kinds."web.unit"]
repo = "web"
cmd = ["pnpm", "exec", "vitest", "run", "--reporter=json"]   # jest: ["npx", "--no-install", "jest", "--json", "--ci"]
parser = "jest-json"                                          # natija logdan; boshqa runner — `npm test`, parser = "exit"
requires = ["node_modules"]       # bog'liqliklar o'rnatilmagan bo'lsa — «error»; Sinovçi o'zi o'rnatmaydi

[kinds."web.static"]
repo = "web"
cmd = ["pnpm", "exec", "eslint", "-f", "json", "."]
parser = "eslint"
requires = ["node_modules"]
```

`go.mod` — stek `go`: `be.unit` (`go test -json ./...`, parser `go-test`; kompilyatsiya xatosi — paket bo'yicha «error»)
va `be.static` (`go vet ./...`).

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

Git klon va ochilgan arxivlar `~/.local/share/sinovchi/sources/<loyiha>/` da turadi; manba joyiga hech narsa yozilmaydi,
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
Playwright paketi Sinovçi'ning o'z papkasiga (`~/.local/share/sinovchi/tools`), brauzer — Playwright'ning standart keshiga
(`~/Library/Caches/ms-playwright`) o'rnatiladi: `sinovchi tools install playwright` (internetdan yuklanadi, loyiha repo'lariga tegmaydi).
Boshqa joydagi modul — `SINOVCHI_PLAYWRIGHT=<yo'l>/node_modules/playwright`.

Har AC — `acceptance` suite'ida bitta holat: o'tdi / yiqildi / bajarib bo'lmadi (ssenariy yo'q, vosita yo'q, yozuvchi so'rov
`allow_writes = false` da). Har ssenariy uchun `media/acceptance/AC*.html` — qadamlar vaqt bo'yicha ochiladigan replay
(web'da video va skrinshotlar bilan). Ma'lumotlar faqat sintetik; javoblar va loglar redact'dan o'tadi.

## Loyihaçi plagini

Yadro Loyihaçi'ga bog'liq emas; `adapters/loyihachi/` — yupqa qatlam (`plugin.json` → `loyihachi qa …`).
Plaginni o'rnatish va yoqish — loyiha boshqaruvchisining ishi (`loyihachi plugin add …`).

```
loyihachi qa init [--force]                      # LOYIHACHI_REPOS dan konfiguratsiya (repo kalitlari — Loyihaçi'nikidek)
loyihachi qa run [--spec NNNN] [-k TUR …] [--dry-run] [--no-backlog]
loyihachi qa publish [RUN] [--spec NNNN]          # mavjud yugurishni qayta berish
loyihachi qa status
loyihachi qa verify [--spec NNNN] [--no-regression]   # vazifani AC bo'yicha tekshirish
loyihachi qa scenario init|check [--spec NNNN]
```

`qa run` testlarni Sinovçi yadrosi bilan yuritadi, so'ng natijani faqat `loyihachi` CLI orqali qaytaradi:

- **Spec jadvali** — har tur uchun `loyihachi spec results set` (o'tdi → `pass` «N/N», yiqildi → `fail` birinchi nomlar
  bilan, bajarilmadi → `fail`, taalluqli emas → `skip` sabab bilan). Regressiya — `hammasi` qatorida; to'liq yugurishda
  «Qo'lda QA (dev stend)» `pending` bo'lib qoladi. Repo jadvalga Loyihaçi roli (backend/mobile) bilan beriladi.
- **Backlog** — `loyihachi backlog add --source qa`: xavfsizlik topilmalari → yuqori, yangi regressiyalar va
  bajarilmagan turlar → o'rta (bir yugurishda ko'pi bilan 20; dublikatni platforma aniqlaydi).
- **Panel** — `<loyiha>/.workspace/plugins/qa/status.json` (kartochkalar, jadval, havolalar) va hisobot nusxasi
  `reports/<run_id>/` (`.log` → `.log.txt`, oxirgi `keep_reports` ta saqlanadi).

Exit kodlari: 0 — hammasi o'tdi, 1 — yiqilganlar bor, 2 — foydalanish/konfiguratsiya xatosi, 3 — platformaga
yozishda xato. `--dry-run` platformaga hech narsa yozmaydi, faqat buyruqlarni ko'rsatadi.

## Ishlab chiqish
```bash
python3 -m unittest discover -s tests -q
python3 scripts/scan.py
```
