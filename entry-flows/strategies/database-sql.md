---
id: database-sql
title: Kod w bazie danych — Oracle PL/SQL, PostgreSQL PL/pgSQL, SQL Server T-SQL, MySQL (procedury, pakiety, triggery, joby, skrypty)
languages: [.sql, .pls, .plsql, .pkb, .pks, .prc, .fnc, .trg, .vw, .ddl, .psql, .tsql]
codegraph: "no"
unit: ask
unit_options:
  - {unit: class, label: "pakiet (PACKAGE)", when: "Oracle z pakietami — pakiet ma API (specyfikacja) i stan, najbliżej klasy; procedury spoza pakietów lądują w jednostce = plik"}
  - {unit: file, label: "plik skryptu", when: "brak pakietów; jeden plik = jedna procedura/trigger albo spójny skrypt"}
  - {unit: module, label: "katalog / schemat", when: "skrypty pogrupowane katalogami per schemat lub moduł"}
detect:
  files: ["*.sql", "*.pkb", "*.pks", "*.trg", "*.prc"]
  text: [CREATE OR REPLACE PACKAGE, CREATE OR REPLACE TRIGGER, CREATE OR REPLACE PROCEDURE, CREATE PROCEDURE, CREATE TRIGGER, DBMS_SCHEDULER, LANGUAGE plpgsql]
rules: [codegraph, database_sql]
status: implemented
---
Kiedy: logika systemu (całość lub część) siedzi w bazie. Gdy obok jest aplikacja na wspieranym języku, ta strategia
działa jako druga: aplikacja idzie przez codegraph, a skrypty bazy widać w `db_entries` overlayu (sql_reach). Pełny
graf bazy buduje się tą strategią, gdy chcesz przebiegów WEWNĄTRZ bazy (trigger → procedura → tabela).

## Dlaczego bez codegraph
codegraph 1.6.2 nie parsuje SQL ani PL/SQL (brak w Supported Languages) → fallback: `graph.db` w schemacie codegraph,
budowany deterministycznie przez `scripts/extract_sql.py` (bez LLM), potem te same kroki co zawsze.

## Jednostka wyniku (Krok 0b)
Technologia nie ma klas, więc `unit: ask`. Agent zagląda do repo (czy są `CREATE PACKAGE`, jak wyglądają katalogi),
wybiera z `unit_options` rekomendację i pyta użytkownika przez `AskUserQuestion` — rekomendacja jako pierwsza opcja.
Pakiet jest modelowany jako węzeł `class`, więc `unit: class` daje wynik per pakiet bez zmian w rdzeniu.

## Węzły (extract_sql.py)
- `class` — `CREATE [OR REPLACE] PACKAGE [BODY] <nazwa>` (specyfikacja i body to jeden węzeł; rozpiętość = body).
- `function` — `PROCEDURE`/`FUNCTION` w body pakietu, samodzielne `CREATE PROCEDURE|FUNCTION`, `CREATE TRIGGER`,
  `CREATE VIEW`, job (`DBMS_SCHEDULER.CREATE_JOB(job_action => '…')`, `DBMS_JOB.SUBMIT`), skrypt bez jednostek
  (węzeł = cały plik). Znaczniki w `decorators`: `trigger` + `ON:<TABELA>` + zdarzenie, `db-job`, `migration`
  (ścieżka Flyway/Liquibase/`V1__`), `script`, `view`, `public` (procedura w specyfikacji pakietu albo samodzielna).

## Krawędzie
`calls` z `pkg.proc(`, `proc(` (ten sam pakiet albo samodzielna), `EXEC[UTE] proc`, `CALL proc`, `PERFORM proc`,
job → procedura z `job_action`, skrypt → `@plik` / `\i plik` / `:r plik`. `EXECUTE IMMEDIATE '<literał>'` daje
krawędź tylko do znanej nazwy z literału, z `metadata.confidence: low`. Nieznane nazwy (funkcje wbudowane, tabele)
nie tworzą węzłów ani krawędzi.

## Wejścia (rules/database_sql.py, po znacznikach węzła)
- **trigger (ON TABELA)** — uruchamiany każdym zapisem do tabeli; łączy się z przebiegami aplikacji, które w nią piszą.
- **job bazodanowy** — harmonogram w bazie.
- **migracja** — jednorazowe dojście do tabel.
- **skrypt (ręczne)** — uruchamiany ręcznie / z deploymentu.
- **procedura publiczna (wołana spoza bazy?)** — w specyfikacji pakietu albo samodzielna, bez wołających w bazie.
  To podejrzane wejście: potwierdź w kodzie aplikacji (`{call pkg.proc(?)}`, `CallableStatement`, `EXEC` z aplikacji).
- Widok nie jest wejściem (czyta tabele, ale nic go nie uruchamia).

## Cel: tabela
Cel podaje się jako `"tables": ["TBL_X"]` (encji w bazie nie ma). `sql_reach.py` szuka instrukcji wprost w ciałach
węzłów (bez komentarzy `--`): wysoka pewność, zapis przy `INSERT/UPDATE/DELETE/MERGE/TRUNCATE` w linii z tabelą.

## Grepy uzupełniające (tanie, celowane)
Konfiguracja harmonogramów poza bazą (cron, SQL Agent jobs w XML), wywołania procedur z aplikacji
(`{call`, `prepareCall`, `EXEC` w stringach) — gdy aplikacja jest w osobnym grafie, zapisz je jako `db_callers`
w raporcie, nie zgaduj krawędzi między grafami.

## Konstrukcja / rola (rules/database_sql.py:classify_node)
| konstrukcja | dowód (znacznik węzła z extract_sql.py) |
|---|---|
| trigger | `trigger` |
| job bazodanowy | `db-job` |
| migracja | `migration` |
| skrypt | `script` |
| widok | `view` |
| procedura pakietu | procedura/funkcja wewnątrz `PACKAGE` (węzeł `class`) |
| procedura | samodzielna `PROCEDURE`/`FUNCTION` w pliku bazy |

Rola: tylko `dostęp-do-celu (zapis / odczyt)` (instrukcja na tabeli celu); inaczej `—`.

## Fallback (cały przebieg)
```
python scripts/extract_sql.py <repo> <workdir>/db.jsonl [--dir database]
python scripts/fallback_db.py <workdir>/graph.db database-sql <workdir>/db.jsonl
# config: "graph_db": "<workdir>/graph.db", "extensions": [".sql", ".pkb", ".pks", ".trg", ...], "tables": [...], "unit": "<wybór>"
python scripts/build_graph.py config.json && python scripts/flows.py config.json && python scripts/export.py config.json
python scripts/verify_overlay.py config.json      # przy fallbacku sprawdza też wszystkie krawędzie graph.db
```
