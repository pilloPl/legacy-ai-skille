---
id: python
title: Python (Django, Flask, FastAPI, Celery, SQLAlchemy)
languages: [.py]
codegraph: start
unit: class
detect:
  files: [requirements.txt, pyproject.toml, setup.py, manage.py, urls.py, celery.py]
  text: [django, flask, fastapi, celery, sqlalchemy]
rules: [codegraph]
status: described
---
## Wejścia (kanał ← jak rozpoznać na węźle grafu)
- **HTTP** ← węzły `route` codegraph (Django `urls.py`, Flask `@app.route`, FastAPI `@router.get`) → widok; DRF `ViewSet` (metody `list/create/retrieve/update/destroy`).
- **job / kolejka** ← Celery `@shared_task`/`@app.task` (+ `beat_schedule`), RQ, APScheduler `add_job`.
- **zdarzenie** ← Django signals `@receiver(post_save, sender=X)`.
- **CLI** ← Django `management/commands/*.py` `handle`, `click`/`typer` komendy, `if __name__ == "__main__"`.

## Luki grafu i reguły nakładek
Dynamiczne typowanie: wywołania `self.x.m()` bez typu, `getattr`, sygnały, `task.delay()` → funkcja zadania. Reguł w Pythonie jeszcze nie ma.

## Cel: encja → tabela
Django `class X(models.Model)` + `Meta.db_table` (domyślnie `app_model`), SQLAlchemy `__tablename__`.

## Dojścia przez SQL
`cursor.execute("…")`, `Model.objects.raw`, `text("…")`.

## Grepy uzupełniające (tanie, celowane)
`settings.py` (`CELERY_BEAT_SCHEDULE`, `INSTALLED_APPS`), migracje Django/Alembic.


## Konstrukcja / rola (labels.py, wspólne domyślne reguły)
Każdy węzeł dostaje `konstrukcja` (czym jest w technologii), `rola` (co robi jako cegiełka) i `pozycja` (wejście / po drodze / cel). Bez dowodu: `—`.

| konstrukcja | dowód na węźle |
|---|---|
| endpoint HTTP | węzeł `route` → handler, adnotacja/dekorator mapowania (`@app.get`/`@router.post`/`@bp.route`) |
| operacja SOAP / endpoint SOAP | `@WebMethod`, `@PayloadRoot` / klasa `@WebService`, `@Endpoint` |
| job | `@shared_task`, `@task`, `@periodic_task` |
| odbiorca kolejki / odbiorca zdarzenia | klasy `*Consumer` / klasy `*Listener` |
| kontroler, serwis, repozytorium, encja, konfiguracja, komponent | adnotacja klasy właściciela (sufiksy klas (`View`/`ViewSet`, `Service`, `Repository`)), inaczej sufiks nazwy klasy (`Controller`, `Service`, `Repository`/`Dao`, `Job`, `Listener`) |
| konstruktor / metoda / funkcja | rodzaj węzła, gdy nic wyżej nie pasuje |

| rola | dowód |
|---|---|
| handler-błędów | `@ExceptionHandler` albo klasa `@ControllerAdvice` |
| walidator | klasa `*Validator` / `*Validation` |
| mapowanie | klasa `*Mapper` / `*Converter` / `*Assembler` |
| dyspozytor | metoda-dyspozytor CG-7 i jej implementacje |
| dostęp-do-celu (zapis / odczyt) | węzeł jest celem (encja, DAO, SQL na tabeli celu), tryb jak w `flows.py` |
| — | brak dowodu (nie zgadujemy) |

## Fallback bez codegraph
Rzadko (Python w pełni obsługiwany).
