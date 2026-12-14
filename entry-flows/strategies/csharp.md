---
id: csharp
title: C# / .NET (ASP.NET Core, Web API, MVC, EF Core, Hangfire, MassTransit)
languages: [.cs, .vb]
codegraph: start
unit: class
detect:
  files: ["*.csproj", "*.sln", appsettings.json, Program.cs, Startup.cs]
  text: [Microsoft.AspNetCore, Microsoft.EntityFrameworkCore, System.Web.Mvc]
rules: [codegraph]
status: described
---
## Wejścia (kanał ← jak rozpoznać na węźle grafu)
- **HTTP** ← węzły `route` codegraph (`[HttpGet("/x")]`) → akcja; minimal API `app.MapGet(...)` (lambda/metoda).
- **job** ← `IHostedService.StartAsync` / `BackgroundService.ExecuteAsync`, Hangfire `RecurringJob.AddOrUpdate(() => X.M())`, Quartz.NET `IJob.Execute`.
- **kolejka** ← MassTransit `IConsumer<T>.Consume`, Azure Service Bus / RabbitMQ handlery, MediatR `INotificationHandler.Handle` (zdarzenie).
- **gRPC** ← klasy dziedziczące `*.Base` z wygenerowanego serwisu; **SignalR** ← metody `Hub`.
- **ręczne** ← `Main` / top-level `Program.cs`.

## Luki grafu i reguły nakładek
Wstrzykiwanie przez interfejs (`services.AddScoped<IX, X>()`) — reguła rozwiązująca rejestracje DI; MediatR `Send` → `IRequestHandler<T>`; rozszerzenia LINQ. Reguł w Pythonie jeszcze nie ma — opisz w raporcie i dopisz `rules/dotnet.py`, gdy pełność pokaże dziurę.

## Cel: encja → tabela
EF Core: `DbSet<E>` w `DbContext`, `[Table("x")]`, `modelBuilder.Entity<E>().ToTable("x")` (owned types i TPH = ta sama tabela).

## Dojścia przez SQL
`FromSqlRaw`/`ExecuteSqlRaw`, Dapper `Query<T>("…")`, `SqlCommand` z literałem.

## Grepy uzupełniające (tanie, celowane)
`Program.cs`/`Startup.cs` (rejestracje DI, `Map*`, hosted services), `appsettings*.json` (crony), migracje EF.


## Konstrukcja / rola (labels.py, wspólne domyślne reguły)
Każdy węzeł dostaje `konstrukcja` (czym jest w technologii), `rola` (co robi jako cegiełka) i `pozycja` (wejście / po drodze / cel). Bez dowodu: `—`.

| konstrukcja | dowód na węźle |
|---|---|
| endpoint HTTP | węzeł `route` → handler, adnotacja/dekorator mapowania (`[HttpGet]`…, `[ApiController]`) |
| operacja SOAP / endpoint SOAP | `@WebMethod`, `@PayloadRoot` / klasa `@WebService`, `@Endpoint` |
| job | nazwa klasy `*Job` (Hangfire/Quartz.NET bez adnotacji) |
| odbiorca kolejki / odbiorca zdarzenia | klasa `*Consumer` / klasa `*Listener`/`*Subscriber` |
| kontroler, serwis, repozytorium, encja, konfiguracja, komponent | adnotacja klasy właściciela (`[ApiController]`, sufiksy `Controller`/`Service`/`Repository`), inaczej sufiks nazwy klasy (`Controller`, `Service`, `Repository`/`Dao`, `Job`, `Listener`) |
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
Rzadko (C# i VB.NET obsługiwane). Inaczej: Roslyn lub regex deklaracji → JSONL → `fallback_db.py`.
