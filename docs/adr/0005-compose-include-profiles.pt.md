# ADR-005: Um único Compose com include e profiles, `just` como linha de comando

| | |
|---|---|
| Status | Aceito — emendado em 2026-12-20 (decisão 8: o arquivo do modo gateway) |
| Data | 2026-12-11 (emenda em 2026-12-20, fase 5) |
| Tarefas | 1.1 (esqueleto), 1.6 (`up --wait`), 1.10 (remoção do CLI 1.x), 5.1 (o arquivo do modo gateway) |

## Contexto

O FlumenData 1.x era conduzido por um CLI Python (`flumen`) e um Makefile. Eles renderizavam templates de configuração (`templates/*.tpl`, `scripts/render_config.py`) em `config/`, que quatro arquivos compose estáticos por tier montavam (`docker-compose.tier0.yml` a `tier3.yml`). O Compose atual (v5) já cuida de ordem de inicialização, healthchecks, jobs de execução única, profiles e `--wait` nativamente, então o CLI e a renderização de templates deixaram de ser necessários. A camada extra é código para manter e esconde o que o Compose realmente executa.

## Decisão

1. **Um único `compose.yaml` que apenas liga as peças.** Os serviços vivem em `compose/*.yaml` (`database`, `storage`, `catalog`, `spark`, `tests`) e entram por `include`. Cada entrada de `include` carrega `versions.env` e `.env` via `env_file`, então o `docker compose` puro e todas as receitas do `just` interpolam os mesmos valores, sem flags `--env-file`. O `project_directory: .` mantém os caminhos relativos ancorados na raiz do repositório.
2. **Configurações comuns por `extends`.** Âncoras YAML não atravessam arquivos incluídos, então o bloco comum (política de restart, `init`, `no-new-privileges`, rotação de logs, `cap_drop`) vive em `compose/_common.yaml`, que **não** é incluído de propósito. Os fragmentos o reutilizam com `extends` (`base`, `hardened`, `jvm`).
3. **Profiles para componentes opcionais.** Sem profile, é o core, sempre ligado. `scale`, `sql`, `bi`, `orchestration`, `bench`, `gateway`, `uc` e `test` são opt-in. Um serviço de que dois profiles precisam lista os dois (o Trino é `profiles: [sql, bi]`), então `docker compose --profile bi up` sobe o que o Superset exige. O padrão respeita o hardware: todo serviço declara `mem_limit`.
4. **Trabalho de inicialização é um serviço one-shot, não um script.** `storage-init` e `postgres-init` são serviços que rodam uma vez e terminam. Um serviço de longa duração que depende deles declara `depends_on` com `condition: service_completed_successfully`. É isso que faz o `docker compose up --wait` só retornar quando a stack inteira está pronta, sem script externo de espera.
5. **Configuração estática, credenciais no ambiente.** As configurações são arquivos em `conf/`, montados somente leitura (a edição vale no próximo restart). Os segredos são variáveis de ambiente do `.env`, geradas por `scripts/gen-secrets.sh`. Não há `container_name`. Os nomes das redes são fixos de propósito (os auxiliares com `--network flumendata_net` dependem deles), então uma segunda cópia da stack precisa de outros nomes de rede.
6. **O `just` é a interface do usuário.** As receitas do `justfile` são wrappers finos sobre o `docker compose`: `init`, `build`, `up`, `down`, `ps`, `logs`, `health`, `config`, `psql`, `scale-on`, `scale-off`, `test`, `clean` e os auxiliares de CI. Tudo que uma receita faz pode ser feito à mão com `docker compose`.
7. **Imagens construídas localmente usam `pull_policy: never`.** Elas são construídas pelo `docker buildx bake` (ADR-006); o Compose nunca tenta baixá-las.
8. **Uma exceção a "um único `compose.yaml`": o arquivo do modo gateway (tarefa 5.1, [ADR-008](0008-remote-access.md)).** O `compose/gateway-mode.yaml` **não** é um include. É um segundo arquivo de nível superior, selecionado por `COMPOSE_FILE=compose.yaml:compose/gateway-mode.yaml` no `.env`, e sobrescreve serviços dos fragmentos: o Superset e o Airflow não publicam porta, confiam nos cabeçalhos encaminhados do endereço fixo do gateway, as UIs do Spark recebem a URL relativa de reverse proxy `/spark`, e o RustFS recebe a origem do console do gateway na lista de CORS.
    - **Por que um arquivo e não um profile.** Um profile só escolhe quais serviços rodam. Ele não consegue remover uma entrada `ports:` de um serviço que continua ligado, e o ponto do modo é que o Superset e o Airflow não publiquem porta alguma, porque a confiança em proxy deles só é segura quando o gateway é a única entrada de fora da rede Docker.
    - **Como se liga e desliga.** O `just gateway-on` escreve no `.env` tanto o profile `gateway` em `COMPOSE_PROFILES` quanto a linha `COMPOSE_FILE`; o `just gateway-off` remove as duas e remove o container `caddy` (a lógica está em `scripts/gateway-mode.sh`). O Compose lê as duas variáveis do `.env`, então um `docker compose up` simples, executado na raiz do repositório, está no mesmo modo que o `just up`.
    - **Como é protegido.** O `scripts/check-pins.sh` recusa o profile sem o arquivo e o arquivo sem o profile, e confere o resultado resolvido (portas, confiança em proxy, redes). O `just up gateway` é recusado quando o modo não está ligado.
    - **Ressalvas para o Compose puro.** `docker compose -f compose.yaml ...` descarta o arquivo do modo, e qualquer flag `--profile` substitui o `COMPOSE_PROFILES`. A primeira deixa as aplicações nas portas próprias, sem confiança em proxy (a direção segura). A segunda deixa o arquivo do modo ligado sem o gateway: por exemplo, `docker compose --profile bi up` no modo gateway sobe um Superset inalcançável (ele não tem porta), sem erro, porque `depends_on: caddy` é `required: false`. Prefira o `just up`.
    - **A união do `just up`.** O Compose só usa o `COMPOSE_PROFILES` quando nenhuma flag `--profile` é dada, então o `just up` passa como flags os profiles dos argumentos **e** os do `COMPOSE_PROFILES`. Assim, `just up bi` no modo gateway ainda sobe o gateway.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Manter o CLI Python e os quatro compose por tier | A renderização de templates e a espera customizada duplicam o que o Compose faz; o código passa a ser o que se mantém e depura |
| Um único compose gigante | Um arquivo de centenas de linhas mistura assuntos sem relação; o `include` mantém um arquivo por área |
| `extends` do Compose por âncoras YAML | Âncoras não atravessam arquivos |
| Make no lugar do `just` (o Makefile da 1.x) | O `just` tem argumentos nas receitas, lista de receitas (`just --list`) e shell fixo, e não é uma ferramenta de build usada como executor de comandos |
| Script de espera depois do `up -d` | Substituído pelo `up --wait` com dependências `service_completed_successfully` (o `wait-stack.sh` provisório foi removido na tarefa 1.6) |

## Consequências

Positivas:

- O runtime é Compose puro: `docker compose config`, `ps` e `logs` mostram exatamente o que roda. Não há etapa de template.
- O `up --wait` é a verificação de prontidão, e a CI usa o mesmo comando.
- Os profiles deixam um host de 16 GB rodar o core e acrescentar componentes de forma deliberada.

Negativas:

- O Compose v5 e o `just` são requisitos do host (instalados e travados pelo `scripts/bootstrap-host.sh`).
- `include` com `env_file` e `extends` amarram o layout ao comportamento atual do Compose; o plugin do Compose está travado em `versions.env`.
- Os profiles escondem serviços de um `docker compose up` puro. O profile `test` nunca deve ser ativado no `up`; o `just up` o recusa e o `just test` o executa.
- O modo gateway acrescenta um segundo arquivo de nível superior, então a stack tem duas formas (com e sem ele), e quem usa o Compose puro precisa conhecer as ressalvas da decisão 8. A CI roda as duas formas a cada push.

## Implementação

- `compose.yaml`: a lista de `include`, as redes (`default` para clientes, `cluster` para o engine, `gateway` e `edge` para o gateway) e a lista de profiles no cabeçalho.
- `compose/gateway-mode.yaml`, `scripts/gateway-mode.sh` e as receitas `gateway-on` e `gateway-off`: o arquivo do modo e a chave que o liga.
- `compose/_common.yaml`: `base`, `hardened`, `jvm`.
- `compose/*.yaml`: os serviços, one-shots e healthchecks.
- `justfile`: as receitas; `scripts/check-pins.sh` protege a configuração resolvida.
- `docker-bake.hcl` e `images/`: as imagens construídas localmente.

## Referências

- Compose `include`: <https://docs.docker.com/compose/how-tos/multiple-compose-files/include/>
- Compose `extends`: <https://docs.docker.com/compose/how-tos/multiple-compose-files/extends/>
- Profiles e ordem de inicialização do Compose: <https://docs.docker.com/compose/how-tos/profiles/>, <https://docs.docker.com/compose/how-tos/startup-order/>
- `just`: <https://just.systems/man/en/>
- [Plano, seção 3 e tarefas 1.1, 1.6](../roadmap/v2-plan.md)
