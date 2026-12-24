"""0017: server sozlamalari va migratsiyalar."""
import subprocess
import unittest
from types import SimpleNamespace

from helpers import TmpHome, git_repo

from sinovchi import standards
from sinovchi.drivers import infra, migration


def rules(found):
    return [(rule, n) for _, rule, n, _ in found]


class DockerTest(unittest.TestCase):
    def test_bad(self):
        got = infra.dockerfile("FROM node:latest\nENV API_" + "TOKEN=abc123xyz\nRUN apt-get update\nRUN curl https://x.uz/i.sh | sh\nADD src /app\nADD https://x.uz/a.bin /a\nCOPY .env /app/\n")
        self.assertEqual(rules(got), [("docker-teg", 1), ("docker-sir", 2), ("docker-update", 3), ("docker-yuklama", 4), ("docker-add", 5),
                                      ("docker-yuklama", 6), ("docker-sir", 7), ("docker-root", 1)])
        self.assertNotIn("abc123xyz", str(got))

    def test_good_multistage(self):
        text = ("ARG V=1\nFROM golang:1.25 AS build\nRUN apt-get update \\\n  && apt-get install -y git\nARG NPM_TOKEN\nENV PASSWORD_FILE=/run/secrets/x DB_PASSWORD=$X\n"
                "ADD rootfs.tar.gz /\nFROM gcr.io/distroless/static:nonroot\nCOPY --from=build /a /a\n")
        self.assertEqual(infra.dockerfile(text), [])
        self.assertEqual(infra.dockerfile("FROM a:1 AS base\nUSER app\nFROM base\nRUN x\n"), [])
        self.assertEqual(rules(infra.dockerfile("FROM a:1\nUSER app\nUSER root\n")), [("docker-root", 3)])
        self.assertEqual(rules(infra.dockerfile("FROM a:1\nRUN <<EOF\napt-get update\napt-get install x\nEOF\nUSER 10\n")), [])


COMPOSE = """services:
  app:
    build: .
    image: mening/ilova
    privileged: true
    network_mode: host
    cap_add: [SYS_ADMIN, CHOWN]
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
      - ./data:/data
      - type: bind
        source: /etc
        target: /x
    environment:
      DB_PASSWORD: ${DB_PASSWORD}
      TZ: Asia/Tashkent
  db:
    image: postgres
    ports:
    - "5432:5432"
    - "127.0.0.1:6379:6379"
    environment:
    - POSTGRES_PASSWORD=@@
volumes:
  data:
"""
K8S = """apiVersion: v1
kind: Secret
metadata:
  name: s
stringData:
  kalit: "@@"
---
apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      hostPID: true
      containers:
        - name: a
          image: nginx
          env:
            - name: API_KEY
              value: "@@"
            - name: MODE
              value: prod
          securityContext:
            privileged: true
            capabilities:
              add:
                - ALL
      volumes:
        - name: v
          hostPath:
            path: /
---
apiVersion: v1
kind: Pod
spec:
  containers:
    - name: b
      image: nginx:1.29
      securityContext: 
        runAsNonRoot: true
      resources:
        limits:
          memory: 64Mi
"""
COMPOSE, K8S = (x.replace("@@", "maxfiy" + "1") for x in (COMPOSE, K8S))
FLOW = """on:
  pull_request_target:
    types: [opened]
permissions: write-all
jobs:
  a:
    runs-on: ubuntu-latest
    env:
      TITLE: ${{ github.event.pull_request.title }}
    steps:
      - uses: actions/checkout@v5
        with:
          ref: ${{ github.event.pull_request.head.sha }}
      - uses: begona/amal@v1
      - uses: begona/amal@0123456789abcdef0123456789abcdef01234567 # v1
      - name: x
        run: |
          echo salom
          echo "${{ github.event.issue.title }}"
      - run: echo "$TITLE" ${{ github.sha }}
"""


class YamlTest(unittest.TestCase):
    def test_paths(self):
        text = "a:\n- x: 1\n  y:\n    - 2\n    - 3\n- x: 4\nb: |\n  matn: 5\nc: 6 # izoh\n---\nd: 7\n"
        self.assertEqual([(d, n, "/".join(p), v) for d, n, p, v in infra.walk(text)],
                         [(0, 1, "a", ""), (0, 2, "a/-0/x", "1"), (0, 3, "a/-0/y", ""), (0, 4, "a/-0/y/-0", "2"), (0, 5, "a/-0/y/-1", "3"), (0, 6, "a/-1/x", "4"),
                          (0, 8, "b", "matn: 5"), (0, 9, "c", "6"), (1, 11, "d", "7")])

    def test_compose(self):
        got = infra.compose(COMPOSE)
        self.assertEqual(rules(got), [("imtiyozli", 5), ("host-network", 6), ("ortiqcha-huquq", 7), ("docker-socket", 9), ("server-papkasi", 12),
                                      ("docker-teg", 18), ("ochiq-baza", 20), ("ochiq-sir", 23)])
        self.assertNotIn("maxfiy1", str(got))

    def test_kubernetes(self):
        got = infra.kubernetes(K8S)
        self.assertEqual(sorted(rules(got), key=lambda x: x[1]), [("ochiq-sir", 6), ("host-pid", 13), ("k8s-root", 14), ("xotira-chegarasiz", 14), ("docker-teg", 16),
                                                                 ("ochiq-sir", 19), ("imtiyozli", 23), ("ortiqcha-huquq", 26), ("server-papkasi", 30)])
        self.assertNotIn("maxfiy1", str(got))

    def test_actions(self):
        self.assertEqual(rules(infra.workflow(FLOW)), [("actions-huquq", 4), ("actions-begona-kod", 13), ("actions-versiya", 14), ("actions-inyeksiya", 19)])
        safe = FLOW.replace("pull_request_target", "pull_request")
        self.assertNotIn("actions-begona-kod", [r for r, _ in rules(infra.workflow(safe))])

    def test_every_rule_has_a_number(self):
        import inspect
        import re
        used = set(re.findall(r'"(?:error|warning)"(?: if [^,]+ else "warning")?, "([a-z][\w-]+)"', inspect.getsource(infra)))
        self.assertGreater(len(used), 15)
        self.assertEqual(used - set(standards.INFRA) - {"warning"}, set())
        ids = {i["id"] for s in standards.catalog()["standards"] for i in s["items"]}
        self.assertEqual({x for v in standards.INFRA.values() for x in v if x.startswith("CIS")} - ids, set())


class VerdictTest(unittest.TestCase):
    def test_nothing_to_check_is_not_a_gap(self):
        """Dockerfile yo'q loyiha «qamrov to'liq emas» bo'lib qolmasin; boshqa bajarilmagan tur — bo'ladi."""
        from sinovchi import report

        def level(kind, status):
            done = {"kind": "be.unit", "repo": "a", "status": "passed", "cases": []}
            return report.verdict({"suites": [done, {"kind": kind, "repo": "_all", "status": status, "cases": [], "message": ""}]})[0]
        self.assertEqual([level(k, "not_applicable") for k in ("sec.infra", "src.license", "db.migration")], ["yes"] * 3)
        self.assertEqual([level("sec.deps", "not_applicable"), level("sec.infra", "error")], ["conditional", "no"])


class CheckTest(TmpHome):
    def ctx(self, r):
        return SimpleNamespace(repo="shop", repos={"shop": r}, targets={}, fail_on="error", covers=[], options={}, run_dir=self.tmp / "run")

    def test_infra(self):
        r = git_repo(self.tmp / "r")
        self.assertEqual(infra.check(self.ctx(r))["status"], "not_applicable")
        (r / "Dockerfile").write_text("FROM a\nUSER x\n")
        (r / "tests").mkdir()
        (r / "tests" / "Dockerfile").write_text("FROM a:1\nCOPY .env /\nUSER x\n")
        c = self.ctx(r)
        cases, msg = infra.check(c)
        self.assertEqual({x.name: x.status for x in cases if x.classname != "info"}, {"docker-teg @ Dockerfile:1": "skipped", "docker-sir @ tests/Dockerfile:2": "skipped"})
        self.assertIn("CIS 4.1", c.covers)
        self.assertNotIn("CIS 5.5", c.covers)
        self.assertTrue(msg.startswith("Dockerfile 2; "), msg)
        self.assertEqual(standards.case_refs("sec.infra", "docker-teg @ Dockerfile:1"), ["CIS 4.2"])

    def test_migrations(self):
        r = git_repo(self.tmp / "r")
        self.assertEqual(migration.check(self.ctx(r))["status"], "not_applicable")
        d = r / "src/main/resources/db/migration"
        d.mkdir(parents=True)
        (d / "V1__a.sql").write_text("CREATE TABLE a (id bigserial, j jsonb NOT NULL);\nCREATE INDEX i ON a (id);\n")
        (d / "V2__b.sql").write_text("-- DROP TABLE izoh;\nALTER TABLE a ADD COLUMN b int NOT NULL,\n  ADD COLUMN c int NOT NULL DEFAULT 0, DROP COLUMN j;\n"
                                     "UPDATE a SET b = 1;\nUPDATE a SET b = 1 WHERE id = 2;\nCREATE INDEX k ON a (b);\nINSERT INTO a VALUES ('DELETE FROM a; DROP TABLE a;');\n"
                                     "CREATE FUNCTION f() RETURNS void AS $$ BEGIN DELETE FROM a; END $$ LANGUAGE plpgsql;\nALTER TABLE a DROP CONSTRAINT z;\nDROP TABLE IF EXISTS \"eski\";\n")
        subprocess.run(["git", "-C", str(r), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t", "commit", "-qm", "x"], check=True)
        (d / "V1__a.sql").write_text((d / "V1__a.sql").read_text() + "-- yangi\n")
        (d / "V02__c.sql").write_text("SELECT 1;\n")
        cases, msg = migration.check(self.ctx(r))
        p = "src/main/resources/db/migration/"
        self.assertEqual(sorted((c.name.replace(p, ""), c.status) for c in cases if c.classname != "info"), sorted([
            ("bosh-qiymatsiz @ V2__b.sql:2", "skipped"), ("malumot-yoqoladi @ V2__b.sql:2", "skipped"), ("shartsiz-ozgarish @ V2__b.sql:4", "skipped"),
            ("jadval-qulfi @ V2__b.sql:6", "skipped"), ("malumot-yoqoladi @ V2__b.sql:10", "skipped"), ("eski-ozgargan @ V1__a.sql", "skipped"),
            ("takror-versiya @ V2__b.sql", "failed")]))

    def test_oracle_brackets(self):
        """`ADD (CONSTRAINT …)` ustun emas — haqiqiy loyihada yolg'on signal bo'lgan."""
        got = migration.sql("ALTER TABLE a ADD (CONSTRAINT c CHECK (x IS NOT NULL), d INT DEFAULT 0 NOT NULL);\nALTER TABLE a ADD (e NUMBER(3,1) NOT NULL);\nALTER TABLE a DROP (e, f);\n", False)
        self.assertEqual(rules(migration.sql("ALTER TABLE a ADD b DEC(3,1) DEFAULT 0, DROP COLUMN c;", False)), [("malumot-yoqoladi", 1)])
        self.assertEqual(rules(got), [("bosh-qiymatsiz", 2), ("malumot-yoqoladi", 3), ("malumot-yoqoladi", 3)])

    def test_index_lock_is_postgres_only(self):
        q = "CREATE INDEX i ON a (b);"
        self.assertEqual((rules(migration.sql(q, True)), rules(migration.sql(q, False))), ([("jadval-qulfi", 1)], []))

    def test_code_migrations(self):
        self.assertEqual(rules(migration.script("op.drop_column('a', 'b')\ndef downgrade():\n    op.drop_table('a')\n", ".py")), [("malumot-yoqoladi", 1)])
        self.assertTrue(migration.is_migration("shop/migrations/0002_x.py"))
        self.assertFalse(migration.is_migration("db/migration/U2__x.sql") or migration.is_migration("migrations/1_a.down.sql") or migration.is_migration("sql/report.sql"))


if __name__ == "__main__":
    unittest.main()
