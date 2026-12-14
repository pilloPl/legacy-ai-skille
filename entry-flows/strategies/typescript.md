---
id: typescript
title: TypeScript / JavaScript na Node (NestJS, Express, Fastify, Next.js, TypeORM/Prisma)
languages: [.ts, .tsx, .js, .jsx, .mjs]
codegraph: start
unit: class
detect:
  files: [package.json, tsconfig.json, nest-cli.json, next.config.js, next.config.mjs]
  text: ["@nestjs/", "express", "fastify", "next/"]
rules: [codegraph]
status: described
---
## Wejścia (kanał ← jak rozpoznać na węźle grafu)
- **HTTP** ← węzły `route` codegraph (Express `app.get`, NestJS `@Get`, Next.js `app/api/**/route.ts`) → handler; kolumna `decorators` przechowuje dekoratory TS — rozpoznanie bez czytania plików.
- **kolejka / zdarzenie** ← NestJS `@MessagePattern`/`@EventPattern`, BullMQ `Worker`/`@Process`, `@OnEvent`.
- **job** ← `@Cron`/`@Interval` (NestJS schedule), `node-cron`.
- **GraphQL** ← `@Resolver` + `@Query`/`@Mutation`; **WebSocket** ← `@SubscribeMessage`.
- **ręczne** ← skrypty `bin`/`scripts` z `package.json`.

## Luki grafu i reguły nakładek
DI NestJS przez token/interfejs, `moduleRef.get`, dynamiczne `import()`, wywołania przez obiekty-mapy handlerów. Reguł w Pythonie jeszcze nie ma.

## Cel: encja → tabela
TypeORM `@Entity("x")`, Prisma `schema.prisma` (`model X { … @@map("x") }`), Sequelize `define("x")`, MikroORM.

## Dojścia przez SQL
`query("…")`, Knex `knex("x")`, `prisma.$queryRaw`.

## Grepy uzupełniające (tanie, celowane)
`schema.prisma`, migracje, `package.json` (skrypty), pliki konfiguracji kolejek.


## Konstrukcja / rola (labels.py, wspólne domyślne reguły)
Każdy węzeł dostaje `konstrukcja` (czym jest w technologii), `rola` (co robi jako cegiełka) i `pozycja` (wejście / po drodze / cel). Bez dowodu: `—`.

| konstrukcja | dowód na węźle |
|---|---|
| endpoint HTTP | węzeł `route` → handler, adnotacja/dekorator mapowania (`@Get()`…, Express `router.get`) |
| operacja SOAP / endpoint SOAP | `@WebMethod`, `@PayloadRoot` / klasa `@WebService`, `@Endpoint` |
| job | `@Cron` |
| odbiorca kolejki / odbiorca zdarzenia | `@MessagePattern`, `@EventPattern`, `@Process` / `@OnEvent` |
| kontroler, serwis, repozytorium, encja, konfiguracja, komponent | adnotacja klasy właściciela (`@Controller`, `@Injectable`, `@Entity`, `EntityRepository`), inaczej sufiks nazwy klasy (`Controller`, `Service`, `Repository`/`Dao`, `Job`, `Listener`) |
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
Rzadko (TS/JS w pełni obsługiwane).
