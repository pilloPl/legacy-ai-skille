---
id: java
title: Java / Kotlin na JVM — Spring (Boot, MVC, Data) i Java EE / Jakarta EE (Servlet, JAX-WS, JAX-RS, EJB, JMS, Stripes, Quartz, Hibernate)
languages: [.java, .kt]
codegraph: start
unit: class
detect:
  files: [pom.xml, build.gradle, build.gradle.kts, web.xml, persistence.xml, "*.hbm.xml"]
  text: [org.springframework, javax.servlet, jakarta.servlet, javax.jws, javax.ws.rs, javax.ejb, javax.jms, net.sourceforge.stripes, org.quartz, org.hibernate]
rules: [codegraph, java, spring, jakartaee, jaxws]
status: implemented
---
Moduły reguł mają własne `DETECT` — `spring` i `jakartaee` włączają się tylko, gdy repo ich używa.

## Wejścia (kanał ← jak rozpoznać na węźle grafu)
**Spring**
- **HTTP** ← węzły `route` codegraph (Spring `@GetMapping`/`@RequestMapping`) → handler (reguła CG-5); metody z adnotacją mapowania w klasie `@RestController`/`@Controller`.
- **job** ← `@Scheduled`; `TaskScheduler.schedule(new X)` → `X.run()` (S-3); `@EventListener(ApplicationReadyEvent)` = start aplikacji.
- **kolejka** ← `@KafkaListener`, `@JmsListener`, `@RabbitListener`, `@SqsListener`.
- **zdarzenie** ← `@EventListener` / `@TransactionalEventListener` łączone z `publishEvent` (S-2).
- **SOAP / protokół** ← Spring-WS `@Endpoint` + `@PayloadRoot` (moduł jaxws; OCPP/OCHP/OCPI → kanał „protokół”).
- **ręczne** ← `main`.
Adnotacje Javy nie trafiają do kolumny `decorators` codegraph — reguły czytają tylko linie deklaracji węzła (nie grep repo).

**Java EE / Jakarta EE**
- **HTTP (servlet)** ← klasa `extends HttpServlet` → `doGet/doPost/service`; filtr `doFilter`.
- **HTTP (JAX-RS)** ← `@GET/@POST/…` lub `@Path` na metodzie w klasie z `@Path`.
- **UI (Stripes)** ← publiczne metody `ActionBean` zwracające `Resolution` (pole `return_type` codegraph), `@DefaultHandler`, `@HandlesEvent`.
- **SOAP / protokół** ← `@WebService` / `@WebMethod`; gdy pakiet, namespace lub nazwa wskazuje OCPP/OCHP/OCPI/OICP → kanał „protokół (OCPP 1.6)” itp.
- **job (Quartz)** ← `execute` w klasie `implements Job/StatefulJob`, `executeInternal` w `QuartzJobBean`.
- **job (EJB timer)** ← `@Schedule`, `@Timeout`; **job (start aplikacji)** ← `ServletContextListener.contextInitialized`.
- **kolejka (JMS)** ← `onMessage` w `MessageListener` / `@MessageDriven`.
- **ręczne** ← `main`.

## Luki grafu i reguły nakładek
CG-2 kolizje nazw po importach · CG-3 extends/implements z unresolved_refs · CG-4 typ odbiorcy · CG-6 dispatch na nadpisania · CG-7 dyspozytory (≥15 implementacji = osobne wejścia) · J-1…J-5 rekordy, przeciążenia, `this::m`, łańcuchy, `new X().m()`, `import static` · S-1 metody odziedziczone ze Spring Data (`save`, `findById`) · S-2 publishEvent · S-3 TaskScheduler. Wstrzykiwanie przez interfejs z wieloma implementacjami: sprawdź `@Qualifier`/`@Primary`, inaczej krawędzie do wszystkich (pewność niska).
Dodatkowo w tej epoce: service locator i fabryki (`ServiceLocator.get(X.class)`), JNDI lookup, wywołania przez interfejsy EJB (`@Local`/`@Remote`) — dopisz regułę projektową w `rules/projects/<repo>.py`, gdy pełność (krok 4) pokaże dziurę.

## Cel: encja → tabela
`@Entity` + `@Table(name)`, `@JoinTable`, `@SecondaryTable`, `@CollectionTable`; repozytoria `JpaRepository<E, …>`; zapytania `@Query`.
`@Table` lub mapowania `*.hbm.xml` (`<class name table>`), `orm.xml`; DAO po nazwie pliku (`*Dao`, `*DAO`, `*DaoImpl`).

## Dojścia przez SQL
`JdbcTemplate`/`NamedParameterJdbcTemplate` z literałem SQL, `@Query(nativeQuery = true)`, `EntityManager.createNativeQuery`, jOOQ/MyBatis (mapery XML: `<select id>` → klucz).
`createSQLQuery`/`createNativeQuery`, JDBC `prepareStatement` z literałem, stałe `static final String SQL = "…"`, mapy zapytań w `.properties`/`.xml` (klucz → SQL; pewność niska), `CONNECT BY` na drzewach.

## Grepy uzupełniające (tanie, celowane)
Konfiguracja XML beanów (`<bean class>`, `<task:scheduled>`), `@Scheduled(cron = "${…}")` → properties, mapery MyBatis.
`web.xml` (mapowania servletów i filtrów), `quartz*.xml`/`quartz.properties` (triggery), `ejb-jar.xml`, deskryptory WSDL (namespace protokołu).


## Konstrukcja / rola (labels.py, wspólne domyślne reguły)
Każdy węzeł dostaje `konstrukcja` (czym jest w technologii), `rola` (co robi jako cegiełka) i `pozycja` (wejście / po drodze / cel). Bez dowodu: `—`.

| konstrukcja | dowód na węźle |
|---|---|
| endpoint HTTP | węzeł `route` → handler, adnotacja/dekorator mapowania (`@GetMapping`…, JAX-RS `@GET`/`@Path`) |
| operacja SOAP / endpoint SOAP | `@WebMethod`, `@PayloadRoot` / klasa `@WebService`, `@Endpoint` |
| job | `@Scheduled`, `@Schedule`, `@Timeout` |
| odbiorca kolejki / odbiorca zdarzenia | `@KafkaListener`, `@JmsListener`, `@RabbitListener`, `@SqsListener`, klasa `@MessageDriven` / `@EventListener`, `@TransactionalEventListener` |
| kontroler, serwis, repozytorium, encja, konfiguracja, komponent | adnotacja klasy właściciela (`@RestController`/`@Controller`, `@Service`/`@Stateless`, `@Repository`, `@Entity`, `@Configuration`, `@Component`), inaczej sufiks nazwy klasy (`Controller`, `Service`, `Repository`/`Dao`, `Job`, `Listener`) |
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
Rzadko potrzebny (Java/Kotlin są w pełni obsługiwane). Jeśli CLI niedostępne: węzły z deklaracji klas/metod (parser lub regex), krawędzie `calls` z wywołań `x.m(` z typem pola/zmiennej, JSONL → `fallback_db.py`.
