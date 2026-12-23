# Sinovçi — Loyihaçi plagini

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

Adapter yadroning faqat ochiq API'sini (`sinovchi.api`) ishlatadi; yadro adaptersiz ham to'liq ishlaydi.
