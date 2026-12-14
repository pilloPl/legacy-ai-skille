---
id: php
title: PHP (Laravel, Symfony, Drupal, Doctrine/Eloquent)
languages: [.php]
codegraph: start
unit: class
detect:
  files: [composer.json, artisan, symfony.lock, "*.routing.yml"]
  text: [Illuminate\\, Symfony\\Component, Doctrine\\ORM]
rules: [codegraph]
status: described
---
## Wejścia (kanał ← jak rozpoznać na węźle grafu)
- **HTTP** ← węzły `route` codegraph (Laravel `Route::get`, `Controller@action`, Drupal `*.routing.yml`); Symfony `#[Route]` na akcji.
- **job / kolejka** ← Laravel `ShouldQueue::handle`, `Kernel::schedule`, Symfony Messenger `#[AsMessageHandler]`.
- **zdarzenie** ← Laravel `Listener::handle` (z `EventServiceProvider`), Symfony `EventSubscriberInterface`.
- **CLI** ← Artisan/Symfony `Command::handle/execute`.

## Luki grafu i reguły nakładek
Fasady Laravel (`DB::`, `Cache::`), kontener DI przez nazwę, magiczne `__call`. Reguł w Pythonie jeszcze nie ma.

## Cel: encja → tabela
Eloquent `protected $table`, Doctrine `#[ORM\Table(name)]` / adnotacje.

## Dojścia przez SQL
`DB::select("…")`, `DB::table('x')`, Doctrine DQL/`createNativeQuery`.

## Grepy uzupełniające (tanie, celowane)
`routes/*.php`, `app/Console/Kernel.php`, migracje `database/migrations`.


## Konstrukcja / rola (labels.py, wspólne domyślne reguły)
Każdy węzeł dostaje `konstrukcja` (czym jest w technologii), `rola` (co robi jako cegiełka) i `pozycja` (wejście / po drodze / cel). Bez dowodu: `—`.

| konstrukcja | dowód na węźle |
|---|---|
| endpoint HTTP | węzeł `route` → handler, adnotacja/dekorator mapowania (atrybut `#[Route]` / węzeł `route`) |
| operacja SOAP / endpoint SOAP | `@WebMethod`, `@PayloadRoot` / klasa `@WebService`, `@Endpoint` |
| job | klasy `*Job`/`*Command` (sufiks) |
| odbiorca kolejki / odbiorca zdarzenia | klasy `*Consumer`/`*Handler` / klasy `*Listener`/`*Subscriber` |
| kontroler, serwis, repozytorium, encja, konfiguracja, komponent | adnotacja klasy właściciela (sufiksy `Controller`/`Service`/`Repository`, `#[ORM\Entity]`), inaczej sufiks nazwy klasy (`Controller`, `Service`, `Repository`/`Dao`, `Job`, `Listener`) |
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
Rzadko (PHP w pełni obsługiwany).
