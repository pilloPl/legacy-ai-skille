---
id: <tech-id>                 # nazwa pliku bez .md
title: <czytelna nazwa>
languages: [.ext]             # rozszerzenia źródeł tej technologii
codegraph: start | no         # start = graf startowy z codegraph, potem nakładki; no = fallback do graph.db
unit: class | file | package | module | ask   # jednostka wyniku; ask = technologia bez klas → LLM proponuje, AskUserQuestion
detect:
  files: [<glob plików, np. pom.xml>]
  text: [<fraza w źródłach, np. org.springframework>]
rules: [<moduły ../rules/*.py ładowane dla tej strategii>]
status: implemented | described   # implemented = reguły w Pythonie istnieją; described = tylko opis, agent wykonuje ręcznie
---
## Wejścia (kanał ← jak rozpoznać na węźle grafu)
## Luki grafu i reguły nakładek
## Cel: encja → tabela
## Dojścia przez SQL
## Grepy uzupełniające (tanie, celowane)
## Fallback bez codegraph
## Konstrukcja / rola (tabela: wartość ← dowód na węźle; bez dowodu „—”)
