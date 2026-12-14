# Comandos

O `justfile` na raiz do repositório é a interface de linha de comando do FlumenData. Cada receita é um invólucro fino sobre o `docker compose` ou sobre um script em `scripts/`, e todas rodam a partir da raiz do repositório, em bash, tanto no WSL2 quanto em Linux bare-metal ou num servidor da LAN. O `just` sem argumentos lista as receitas. Duas receitas privadas (`_env`, `_conf_perms`) protegem as outras: a primeira para com uma mensagem clara quando falta o `.env`, a segunda quando algum arquivo em `conf/` ou `tests/` não é legível por todos (veja `init`).

| Receita | O que faz |
|---|---|
| `just init` | Cria o `.env` com segredos aleatórios e os diretórios de dados |
| `just build [alvo...]` | Constrói as imagens do projeto com `docker buildx bake` |
| `just lock <imagem> [args...]` | Regenera o `uv.lock` de uma imagem |
| `just up [profile...]` | Constrói o que a stack precisa, sobe tudo e espera ficar saudável |
| `just down` | Remove containers e redes; mantém volumes e dados |
| `just ps` | Lista os containers |
| `just logs [serviço...]` | Acompanha os logs |
| `just health` | Uma linha por serviço: estado e saúde |
| `just config [--full] [profile...]` | Valida a configuração |
| `just psql [args...]` | Abre o `psql` como superusuário do PostgreSQL |
| `just scale-on`, `just scale-off` | Sobe ou derruba o worker 2 do Spark |
| `just test [args do pytest...]` | Roda os smoke tests contra a stack no ar |
| `just clean [--yes] [--data]` | Remove containers e redes e, com `--data`, também os dados |
| `just lint [verificação...]` | Roda as verificações de lint e consistência do CI |
| `just pins-remote [checksums] [images]` | Confere o `versions.env` com a internet |
| `just trivyignore` | Regenera o `.trivyignore.yaml` |
| `just lock-ci` | Regenera o lock das ferramentas do CI |
| `just scan [imagem...]` | Escaneia as imagens construídas com o Trivy |
| `just test-bootstrap [chave de imagem...]` | Testa o `scripts/bootstrap-host.sh` em containers de distribuições limpas |

## Uso diário

### init

```bash
just init
```

Preparação inicial, segura para repetir. Verifica se `conf/` e `tests/` são legíveis por todos (os containers rodam com outros uids; um checkout com umask 027 ou 077 falha aqui, com a correção `chmod -R a+rX conf tests`; pelo mesmo motivo, nunca ponha uma credencial em `conf/`, que é legível por todos por projeto: os segredos ficam no `.env`), roda o `scripts/gen-secrets.sh`, cria `$DATA_DIR/rustfs` com modo 700 e o marcador `$DATA_DIR/.flumendata-data`, mostra o diretório de dados resolvido e roda o `scripts/check-pins.sh`.

O `scripts/gen-secrets.sh` cria o `.env` a partir do `.env.example` só quando o `.env` não existe, preenche cada segredo vazio com um valor aleatório, define `HOST_UID` e `HOST_GID` e nunca sobrescreve um valor já definido. Rode de novo depois de uma atualização para acrescentar as chaves de que uma versão nova precisa (um `.env` anterior à tarefa 1.6 não tem `SPARK_AUTH_SECRET`). Ele não roda como root.

### up

```bash
just up
just up scale
WAIT_TIMEOUT=900 just up scale
```

Sobe o core mais os profiles que você citar, nesta ordem: a verificação de permissões, o `scripts/check-pins.sh`, o `just build stack` (em cache quando nada mudou) e então `docker compose up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}"`. O `--wait` só retorna quando todo serviço de longa duração está saudável e todo one-shot (`postgres-init`, `storage-init`) terminou com código 0; portanto, quando o `just up` acaba, a stack está pronta. A primeira execução constrói as imagens e demora; as seguintes não precisam de internet enquanto as entradas das imagens não mudarem. Os profiles também podem ficar fixos com `COMPOSE_PROFILES` no `.env`; na fase 1 só existe o `scale`, os outros (`sql`, `bi`, ...) chegam com as suas fases. O `just up test` é recusado: o profile `test` pertence ao `just test`. Aumente o timeout com `WAIT_TIMEOUT=900 just up` (veja [Variáveis de ambiente](environment.md)).

### down

```bash
just down
```

Roda `docker compose --profile '*' down --remove-orphans`: para e remove todos os containers (de todos os profiles) e as duas redes. Os volumes nomeados (PostgreSQL, diretórios de trabalho do Spark) e o `DATA_DIR` ficam, então o `just up` traz os mesmos dados de volta.

### ps

```bash
just ps
```

`docker compose ps -a` para todos os profiles, inclusive os one-shots que já terminaram.

### logs

```bash
just logs
just logs spark-connect hive-metastore
```

Acompanha as últimas 100 linhas e a saída nova de todos os serviços ou só dos que você citar. Ctrl-C encerra.

### health

```bash
just health
```

Uma tabela com serviço, estado e status. Os serviços saudáveis mostram `(healthy)`; os one-shots mostram `Exited (0)`.

### config

```bash
just config
just config scale
just config --full
```

Roda o `scripts/check-pins.sh` e valida a configuração do Compose para todos os profiles, ou só para os que você citar, sem imprimi-la, então os segredos não aparecem. O `--full` imprime o arquivo interpolado, que **contém senhas e chaves do `.env`**: não cole essa saída numa issue.

### psql

```bash
just psql
just psql -d metastore
just psql -d metastore -c '\dt'
```

Abre o `psql` dentro do container do PostgreSQL como superusuário (`POSTGRES_USER`). Os argumentos vão para o `psql`. O PostgreSQL nunca é publicado no host, então este é o caminho de entrada. Mais em [PostgreSQL](../services/postgres.md).

## Workers do Spark

### scale-on e scale-off

```bash
just scale-on
just scale-off
```

O `scale-on` sobe o `spark-worker-2` (profile `scale`) e espera ele ficar saudável; precisa de cerca de 4,5 GiB a mais de memória. O `scale-off` o para e o remove. O `just test` detecta os workers em execução e confere se houve tarefas em cada um. A alocação dinâmica põe executores sob demanda, então o segundo worker só trabalha quando a consulta é grande o bastante para precisar dele.

Se o master do Spark reiniciar sozinho (uma falha, ou um restart fora do Compose, como `docker restart flumendata-spark-master-1`), reinicie o Spark Connect em seguida com `docker compose restart spark-connect`: o master esquece suas aplicações e o driver do Connect não se registra de novo por conta própria. Quando você reinicia o master pelo Compose, o Compose reinicia o Spark Connect por você.

## Testes

### test

```bash
just test
just test -m "not large"
just test -k delta
```

Roda os smoke tests (`pytest` no container `tests`, na rede de clientes) contra a stack no ar e depois confere o log do Hive Metastore. Ele constrói a imagem `tests` quando preciso, descobre quais workers do Spark estão rodando e se recusa a começar se não houver nenhum (rode `just up` antes). Argumentos extras vão para o pytest. A suíte escreve só sob o prefixo `fdsmoke/` e em bancos chamados `fdsmoke_*`, e os remove no fim, então é segura numa stack que guarda os seus dados.

Rode numa stack ociosa, ou com `-m "not large"`: o módulo `large` carrega o driver compartilhado do Spark Connect, o que atrasaria ou interromperia a sessão de outra pessoa ([detalhes](../reference/known-limitations.md#busy-stack-tests)). O código de saída é diferente de zero quando o pytest ou a verificação do log falha. O que a suíte cobre e como ela roda está em [Testes e CI](../development/testing.md).

## Limpeza

### clean

```bash
just clean
just clean --yes
just clean --data
```

Sem flags, pede que você digite `yes` e então faz o que o `just down` faz. O `--yes` pula a pergunta. O `--data` é o destrutivo: remove também **todos os volumes nomeados do projeto** (o PostgreSQL com o metastore, os diretórios de trabalho do Spark) e o `$DATA_DIR/rustfs` (todos os objetos do RustFS). Antes de apagar qualquer coisa, confere que o `DATA_DIR` não é `/`, o seu home, o repositório ou um diretório acima dele, que o diretório tem o marcador `.flumendata-data` escrito pelo `just init`, e então faz você digitar o caminho completo do `DATA_DIR`. O `--data` nunca pode ser pulado, e o `--yes` não vale para ele. As imagens são mantidas nos dois casos.

## Imagens e manutenção

Estas receitas servem a quem altera o repositório; quem só roda a stack precisa de `up`, `test` e das anteriores.

### build

```bash
just build
just build stack
just build spark
just build --no-cache hive
```

Roda `docker buildx bake -f docker-bake.hcl` com cada pin do `versions.env` passado como variável. Alvos: `hive`, `spark`, `tests`; os grupos são `stack` (`hive` e `spark`, o que o `just up` roda) e `default` (os três, o que o CI constrói e escaneia). Argumentos extras vão para o bake. A data de build e o rótulo de revisão vêm do último commit que mexeu nas entradas das imagens (`images/`, `conf/hive`, `conf/spark`, `versions.env`, `docker-bake.hcl`), então um commit só de docs não muda nada. Uma única data de build cobre todas essas entradas, então hoje a mudança em qualquer uma delas reconstrói todas as imagens (a tarefa 1.10 torna a reconstrução por imagem). Alterações não commitadas nesses caminhos acrescentam `-dirty` à revisão. Sem histórico do git a data é fixa (2026-01-01) e a revisão é `unknown`.

### lock

```bash
just lock spark
just lock spark --upgrade-package pyarrow
```

Regenera o `images/<imagem>/uv.lock` a partir do `pyproject.toml`, com o `uv` travado dentro do container Python travado; o arquivo é escrito com o seu usuário. Argumentos extras vão para o `uv lock`.

### lint

```bash
just lint
just lint mkdocs bilingual
```

Roda o `scripts/ci/lint.sh` com as ferramentas travadas em containers. Sem argumento roda todas as verificações; com argumentos, só as citadas: `hadolint`, `shellcheck`, `yamllint`, `ruff`, `actionlint`, `versions`, `docs-versions`, `bilingual`, `trivyignore`, `renovate`, `pins`, `conf`, `relock`, `mkdocs`.

### pins-remote

```bash
just pins-remote
just pins-remote checksums
just pins-remote images
```

Precisa de internet e baixa algumas centenas de MB: confere o checksum de cada artefato para as duas arquiteturas de CPU (`checksums`) e se cada digest de imagem é servido pelo seu registry como índice multi-arch (`images`).

### trivyignore

```bash
just trivyignore
```

Regenera o `.trivyignore.yaml` a partir da tabela de riscos aceitos da [página de compatibilidade](../reference/compatibility.md). Rode depois de revisar essa tabela.

### lock-ci

```bash
just lock-ci
```

Regenera o `tools/ci/uv.lock`, o lock das ferramentas Python que o CI usa (mkdocs e outras).

### scan

```bash
just scan
```

Verifica o Trivy travado com o cosign e então escaneia as imagens construídas: o grupo default do bake, ou os nomes de imagem que você passar (o `scripts/ci/image-list.sh` os imprime). Achados HIGH e CRITICAL falham a execução, a menos que estejam aceitos no `.trivyignore.yaml`. Precisa do `just build` antes; a imagem do Spark demora.

### test-bootstrap

```bash
just test-bootstrap
just test-bootstrap UBUNTU_2404_IMAGE
```

Roda os testes de função do `scripts/bootstrap-host.sh` em containers de distribuições limpas (cada release de Ubuntu e Debian que o script suporta), uma vez como root e outra como usuário sem privilégios. Os argumentos são chaves do `versions.env`.
