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

## Ishlab chiqish
```bash
python3 -m unittest discover -s tests -q
python3 scripts/scan.py
```
